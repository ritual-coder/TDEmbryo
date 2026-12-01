"""The gene pool: the vocabulary of operators a genome can express.

Two jobs live here.  First, reading the pool -- either from a COMP the user
drags nodes into, or from an explicit list.  Second, *characterising* it: how
many inputs each operator needs, and therefore whether it can act as a source,
a filter or a combiner.

Characterisation is the expensive part, because the only reliable way to ask
TouchDesigner "how many inputs does a Composite TOP take" is to build one and
look.  v1 rebuilt and destroyed the entire pool on every single generation.
Here the answer is cached per operator type for the lifetime of the process,
so an evolutionary run of a thousand generations pays for it exactly once.
"""

from __future__ import annotations

from dataclasses import dataclass

import td

from . import config
from .log import Log


@dataclass(frozen=True)
class OpSpec:
    """What we know about one operator type."""

    op_type: str
    family: str
    min_inputs: int
    max_inputs: int

    @property
    def required_inputs(self) -> int:
        """Inputs this operator needs before it produces anything meaningful.

        TouchDesigner reports ``minInputs`` of 1 for Composite TOP, which is
        technically true and practically useless -- a composite of one thing is
        a pass-through.  Types listed in :data:`config.FORCED_COMBINERS` are
        held to a floor of two.
        """
        if self.op_type in config.FORCED_COMBINERS:
            return max(self.min_inputs, 2)
        return self.min_inputs

    @property
    def accepts_inputs(self) -> bool:
        return self.max_inputs != 0

    @property
    def is_generator(self) -> bool:
        """Needs nothing, so it can start a chain."""
        return self.required_inputs == 0

    @property
    def is_combiner(self) -> bool:
        """Needs two or more sources, so it can join chains."""
        return self.required_inputs > 1

    @property
    def is_filter(self) -> bool:
        """Needs exactly one source, so it extends a chain."""
        return self.required_inputs == 1


#: Process-wide cache of ``op_type -> OpSpec``.  Operator input arity is a
#: property of the TouchDesigner build, not of any project, so this is safe to
#: share across every EmbryoEngine instance in the process.
_SPEC_CACHE: dict[str, OpSpec | None] = {}


def clear_spec_cache() -> None:
    """Forget every characterisation.  Only needed if you are hot-reloading."""
    _SPEC_CACHE.clear()


def _comp_ports(comp, prefix: str) -> list:
    """The COMP's own in/out operators (inTOP, outCHOP...), in name order.

    An exact match: infoCHOP or inverseCurveSOP also start with 'in'.
    """
    try:
        return sorted((c for c in comp.children
                       if c.family in config.SOURCE_SELECT and c.OPType == prefix + c.family),
                      key=lambda c: c.name)
    except Exception:
        return []


def comp_gene_key(op) -> str | None:
    """'comp:<name>' for a pool COMP with an out operator inside, else None.

    Such a COMP is the user's own tool (a glitch, a feedback rig) and is grown
    whole. A COMP without one -- a light, a camera, an empty base -- keeps its
    plain type, so pools and genomes that had one build exactly as before.
    """
    if not getattr(op, 'isCOMP', False) or not _comp_ports(op, 'out'):
        return None
    return config.COMP_GENE_PREFIX + op.name


def comp_gene_spec(comp, key: str) -> OpSpec | None:
    """Family = its first out operator's; inputs = its in operators of that family.

    shortcut: one family per COMP -- in operators of another family are left
    unwired; a COMP mixing families would need per-connector family routing.
    """
    outs = _comp_ports(comp, 'out') if comp is not None else []
    if not outs:
        return None
    family = outs[0].family
    ins = [c for c in _comp_ports(comp, 'in') if c.family == family]
    return OpSpec(op_type=key, family=family, min_inputs=len(ins), max_inputs=len(ins))


class GenePool:
    """A characterised collection of operator types."""

    def __init__(self, log: Log):
        self.log = log
        self.op_types: list[str] = list(config.DEFAULT_OP_POOL)
        #: The pool operator behind each entry of op_types (None when the pool
        #: is not a COMP): its hand-set parameters are copied onto every node
        #: grown from it, so a moviefileinTOP keeps YOUR clip.
        self.exemplars: list = [None] * len(self.op_types)
        self.specs: dict[str, OpSpec] = {}
        self.generators: dict[str, list[str]] = {}
        self.combiners: dict[str, list[str]] = {}
        self.filters: dict[str, list[str]] = {}
        self.source = 'default'

    # -- reading ------------------------------------------------------------

    def load_from_comp(self, owner_comp, comp_name: str = config.DEFAULT_GENEPOOL_COMP) -> bool:
        """Read the pool from the immediate children of a COMP.

        Duplicates are preserved deliberately: dropping three Noise TOPs into
        the GenePool is how you weight the pool towards noise.
        """
        pool_comp = owner_comp.op(comp_name)
        if pool_comp is None:
            self.log.warn(
                f"No COMP named '{comp_name}' inside {owner_comp.name}; "
                f'falling back to the built-in pool. Check the Genepool parameter.',
                once=True)
            return False
        if not pool_comp.isCOMP:
            self.log.warn(f"'{comp_name}' exists but is not a COMP; ignoring it.")
            return False

        scanned, exemplars = [], []
        for child in pool_comp.findChildren(depth=1):
            # Skip docked companions.  Several operators auto-create a helper
            # (rampTOP its <name>_keys table, glslTOP its shader DATs); those
            # belong to their host, not to the vocabulary.  Scanning them adds
            # a phantom gene -- and a whole phantom family branch downstream.
            if getattr(child, 'dock', None) is not None:
                continue
            # Bypassed = switched off: out of the vocabulary, kept in the pool.
            if getattr(child, 'bypass', False):
                continue
            scanned.append(comp_gene_key(child) or getattr(child, 'OPType', type(child).__name__))
            exemplars.append(child)
        if not scanned:
            self.log.warn(f"'{comp_name}' is empty; falling back to the previous pool.")
            return False

        self.op_types = scanned
        self.exemplars = exemplars
        self.source = comp_name
        unique = len(set(scanned))
        self.log.info(f'Loaded {len(scanned)} genes ({unique} distinct types) from {comp_name}.')
        return True

    def load_default(self) -> None:
        """Fall back to the built-in vocabulary.

        This has to REPLACE the current list, not merely be announced.  Leaving
        the previous pool in place means renaming or deleting the GenePool COMP
        silently keeps generating from a vocabulary that is no longer there,
        while the log cheerfully reports the default pool is in use.
        """
        self.op_types = list(config.DEFAULT_OP_POOL)
        self.exemplars = [None] * len(self.op_types)
        self.source = 'built-in default'
        self.log.info(f'Using the built-in default pool ({len(self.op_types)} genes).')

    def load_from_list(self, op_types) -> bool:
        cleaned = [str(t) for t in op_types if t]
        if not cleaned:
            return False
        self.op_types = cleaned
        self.exemplars = [None] * len(cleaned)
        self.source = 'explicit list'
        self.log.info(f'Loaded {len(cleaned)} genes from an explicit pool.')
        return True

    # -- characterisation ---------------------------------------------------

    def characterise(self, owner_comp) -> None:
        """Populate :attr:`specs` and the generator/filter/combiner indexes.

        Unknown types are probed by building one throwaway node and reading its
        arity.  The probe is destroyed in a ``finally``, so a type that raises
        on creation cannot strand an analyzer node in the network -- the v1 bug
        that left ``embryoTempAnalyzer1..n`` behind forever.
        """
        self.specs = {}
        for op_type in dict.fromkeys(self.op_types):  # dedupe, keep order
            if op_type.startswith(config.COMP_GENE_PREFIX):
                # Read off the user's COMP every time, never cached: its in/out
                # operators are theirs to edit between builds.
                spec = comp_gene_spec(self.exemplar_for(op_type), op_type)
                if spec is not None:
                    self.specs[op_type] = spec
                continue
            spec = _SPEC_CACHE.get(op_type, ...)
            if spec is ...:
                spec = self._probe(owner_comp, op_type)
                _SPEC_CACHE[op_type] = spec
            if spec is None:
                self.log.warn(
                    f"'{op_type}' is not a usable operator type; dropping it from the pool.",
                    once=True,
                )
                continue
            self.specs[op_type] = spec

        self.generators = {}
        self.combiners = {}
        self.filters = {}
        for family in config.KNOWN_FAMILIES:
            self.generators[family] = []
            self.combiners[family] = []
            self.filters[family] = []

        for op_type, spec in self.specs.items():
            for index in (self.generators, self.combiners, self.filters):
                index.setdefault(spec.family, [])
            if spec.is_generator:
                self.generators[spec.family].append(op_type)
            elif spec.is_combiner:
                self.combiners[spec.family].append(op_type)
            else:
                self.filters[spec.family].append(op_type)

        self._report()

    def _probe(self, owner_comp, op_type: str) -> OpSpec | None:
        """Build one node of ``op_type``, read its arity, destroy it."""
        op_class = getattr(td, op_type, None)
        if op_class is None:
            return None

        temp = None
        try:
            temp = owner_comp.create(op_class, config.ANALYZER_NAME)
            return OpSpec(
                op_type=op_type,
                family=temp.family,
                min_inputs=int(temp.minInputs),
                max_inputs=int(temp.maxInputs),
            )
        except Exception as exc:
            self.log.error(f"could not characterise '{op_type}'", exc)
            return None
        finally:
            if temp is not None:
                try:
                    temp.destroy()
                except Exception:
                    # Leave the tag on it so ClearNetwork sweeps it next time.
                    try:
                        temp.tags.add(config.EMBRYO_TAG)
                    except Exception:
                        pass

    def _report(self) -> None:
        families = sorted({spec.family for spec in self.specs.values()})
        parts = [
            f'{family}[{len(self.generators.get(family, []))}gen '
            f'{len(self.filters.get(family, []))}flt '
            f'{len(self.combiners.get(family, []))}cmb]'
            for family in families
        ]
        self.log.info(f'Pool characterised: {" ".join(parts) if parts else "(empty)"}')

    # -- queries ------------------------------------------------------------

    def __len__(self) -> int:
        return len(self.op_types)

    @property
    def usable_types(self) -> list[str]:
        """Pool entries that survived characterisation, duplicates intact."""
        return [t for t in self.op_types if t in self.specs]

    @property
    def usable_exemplars(self) -> list:
        """The pool operator behind each entry of :attr:`usable_types`."""
        return [e for t, e in zip(self.op_types, self.exemplars) if t in self.specs]

    def fingerprint(self) -> dict:
        """A short id for this vocabulary: types in order plus hand-set settings.

        Both decide what a genome builds -- the genes index the types, and the
        settings are copied onto the nodes -- so either changing means a saved
        genome will no longer rebuild the same network.
        """
        import hashlib
        import json
        parts = []
        for op_type, exemplar in zip(self.usable_types, self.usable_exemplars):
            settings = []
            try:
                if exemplar is not None and exemplar.valid:
                    settings = sorted(f'{p.name}={p.val}' for p in exemplar.pars()
                                      if not p.isDefault and not p.isOP and p.page is not None
                                      and p.mode.name == 'CONSTANT')
                    # A different shader / ramp keys is a different network too.
                    settings += sorted(
                        d.name[len(exemplar.name):] + '=' + hashlib.sha256(d.text.encode()).hexdigest()[:8]
                        for d in exemplar.docked if d.OPType in ('textDAT', 'tableDAT'))
            except Exception:
                pass
            parts.append([op_type, settings])
        digest = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:12]
        return {'id': digest, 'genes': len(parts)}

    def exemplar_for(self, op_type: str):
        """The first pool operator of ``op_type``, or None."""
        for t, e in zip(self.op_types, self.exemplars):
            if t == op_type and e is not None:
                return e
        return None

    def spec_for(self, op) -> OpSpec | None:
        """Look up the spec for a live operator, probing if it came from
        outside the pool (an injected fallback generator, say)."""
        try:
            for tag in op.tags:
                if tag.startswith(config.COMP_GENE_TAG):
                    return self.specs.get(tag[len(config.COMP_GENE_TAG):])
        except Exception:
            pass
        op_type = getattr(op, 'OPType', type(op).__name__)
        spec = self.specs.get(op_type)
        if spec is not None:
            return spec
        cached = _SPEC_CACHE.get(op_type)
        if cached is not None:
            return cached
        # Build a spec straight off the live node; no probe needed.
        try:
            spec = OpSpec(op_type, op.family, int(op.minInputs), int(op.maxInputs))
        except Exception:
            return None
        _SPEC_CACHE[op_type] = spec
        return spec

    def generator_for(self, family: str) -> str | None:
        """A generator type for ``family``, preferring the user's own pool."""
        choices = self.generators.get(family)
        if choices:
            return choices[0]
        fallback = config.FALLBACK_GENERATORS.get(family)
        if fallback:
            self.log.warn(
                f'No {family} generator in the gene pool; using {fallback} to repair '
                f'starved inputs. Add one to your GenePool COMP to control this.',
                once=True,
            )
        return fallback

    def merge_safe_combiners(self, family: str) -> list[str]:
        """Pool combiners for ``family`` that actually blend their inputs.

        Arity is not enough to qualify.  See
        :data:`config.MERGE_SAFE_COMBINERS` -- an operator whose second input is
        a control map rather than an image destroys the picture when chained.
        """
        safe = config.MERGE_SAFE_COMBINERS.get(family, frozenset())
        return [t for t in self.combiners.get(family, []) if t in safe]

    def combiner_for(self, family: str) -> str | None:
        """A combiner type for ``family``, preferring the user's own pool."""
        choices = self.merge_safe_combiners(family)
        if choices:
            return choices[0]

        unsafe = [t for t in self.combiners.get(family, [])
                  if t not in config.MERGE_SAFE_COMBINERS.get(family, frozenset())]
        fallback = config.FALLBACK_COMBINERS.get(family)
        if fallback and unsafe:
            self.log.warn(
                f'The {family} combiners in the gene pool ({", ".join(sorted(set(unsafe)))}) '
                f'take a second input but do not blend it -- chaining them to converge '
                f'outputs flattens the result. Using {fallback} instead. They are still '
                f'expressed as ordinary nodes.',
                once=True,
            )
        elif fallback:
            self.log.warn(
                f'No {family} combiner in the gene pool; using {fallback} to converge '
                f'outputs. Add one to your GenePool COMP to control this.',
                once=True,
            )
        return fallback

    def pick_generator(self, family: str, draw: int) -> str | None:
        """A DNA-selected generator for ``family``."""
        choices = self.generators.get(family)
        if choices:
            return choices[draw % len(choices)]
        return self.generator_for(family)

    def pick_combiner(self, family: str, draw: int) -> str | None:
        """A DNA-selected combiner for ``family``, restricted to blenders."""
        choices = self.merge_safe_combiners(family)
        if choices:
            return choices[draw % len(choices)]
        return self.combiner_for(family)
