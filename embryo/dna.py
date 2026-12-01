"""The genome: three parallel gene arrays plus the operations on them.

This module is deliberately free of any TouchDesigner import.  A genome is
plain data, so it can be created, mutated, crossed, serialised and unit-tested
outside of TD entirely -- which is also what makes an evolutionary loop
practical to drive from a script or an external process.

Gene semantics
--------------
``function_genes``
    One integer per cell, selecting an operator type out of the gene pool.
    Range is :data:`GENE_MAX` so that ``gene % len(pool)`` is close to uniform
    for any realistic pool size.

``topology_genes``
    One integer per cell.  A single gene has to supply several independent
    decisions (which source feeds input 0, input 1, which node a Select TOP
    points at, ...), so consumers never do arithmetic on the gene directly --
    they call :func:`derive`, which mixes the gene with a salt to produce
    well-distributed, reproducible sub-draws.

``metric_genes``
    One float in ``[0.0, 1.0)`` per cell, seeding that cell's parameter values.

``route_genes``
    One entry per family, choosing HOW that family reaches the output when
    there is more than one legal way.  Geometry can be rendered or rasterised;
    a CHOP can drive alone or drive and be drawn.

``output_genes``
    A short fixed-length array, one entry per convergeable family.  In
    ``select`` output mode each entry chooses WHICH node of that family is the
    result.  This is the piece that makes the thing genuinely Cartesian Genetic
    Programming: with an explicit output, the nodes that do not feed it are
    neutral genes -- inert now, but reachable by a later mutation.  Without it
    every node is forced into the result and there is no neutral drift, which
    is the mechanism that makes CGP evolvable in the first place.

``bridge_genes``
    Switches for features that must not change an existing look: index 0, a
    MAT textured by a generated TOP when the pool has none (then on with
    probability ``Bridgechance``); index 1, modulation styles -- shaped,
    depth-varied, gesture-coupled CHOP modulation; index 2, a damped feedback
    loop on the TOP chain (also gated by ``Bridgechance``). ``0`` means OFF, and every
    genome starts that way -- from a seed or from an older file -- so v3
    reproduces every v2 network exactly. Only a mutation can switch one on.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

#: Upper bound (inclusive) for function and topology genes.
GENE_MAX = 2 ** 31 - 1

_MASK64 = (1 << 64) - 1
_GOLDEN = 0x9E3779B97F4A7C15

DNA_FORMAT_VERSION = 5

#: How many output genes a genome carries.  One per entry of
#: ``config.CONVERGE_FAMILIES``, with headroom, kept as a fixed-length array so
#: the JSON shape does not change with the pool.
OUTPUT_GENE_COUNT = 6

#: One route gene per family: which way that family reaches the single output
#: when more than one way is legal -- a POP can be rendered as lit geometry or
#: rasterised straight to a TOP, and those look nothing alike.
ROUTE_GENE_COUNT = 6

#: One bridge gene per bridge kind, with headroom. 0 = off (see module doc).
BRIDGE_GENE_COUNT = 4
BRIDGE_MATERIAL = 0
MODULATION_STYLE = 1
BRIDGE_FEEDBACK = 2


# ---------------------------------------------------------------------------
# Deterministic gene mixing
# ---------------------------------------------------------------------------

def mix64(*values: object) -> int:
    """Hash any number of values into a well-distributed 64-bit integer.

    This is a splitmix64-style finaliser.  It replaces v1's ``seed + idx * 997``
    trick, which produced strongly correlated draws (consecutive inputs of the
    same node landed on neighbouring sources) and made the topology cluster
    instead of sampling the DNA.

    Strings are folded in by codepoint so callers can salt with a readable name
    such as ``'input'`` or a parameter name.
    """
    h = _GOLDEN
    for value in values:
        if isinstance(value, str):
            chunk = 0
            for char in value:
                chunk = (chunk * 131 + ord(char)) & _MASK64
        elif isinstance(value, float):
            chunk = int(value * (1 << 32)) & _MASK64
        else:
            chunk = int(value) & _MASK64
        h = (h ^ chunk) & _MASK64
        h = (h * 0xBF58476D1CE4E5B9) & _MASK64
        h ^= h >> 31
        h = (h * 0x94D049BB133111EB) & _MASK64
        h ^= h >> 33
    return h


def derive(gene: int, *salt: object) -> int:
    """A reproducible, independent sub-draw from a single gene."""
    return mix64(gene, *salt)


def derive_unit(gene: int, *salt: object) -> float:
    """A reproducible sub-draw from a gene, as a float in ``[0.0, 1.0)``."""
    return (derive(gene, *salt) >> 11) / float(1 << 53)


# ---------------------------------------------------------------------------
# Genome
# ---------------------------------------------------------------------------

@dataclass
class DNA:
    """A complete Embryo genome.

    The three arrays are always the same length; that length is the cell count
    of the phenotype before any repair nodes are injected.
    """

    function_genes: list[int] = field(default_factory=list)
    topology_genes: list[int] = field(default_factory=list)
    metric_genes: list[float] = field(default_factory=list)

    #: One output selector per convergeable family. Fixed length; see
    #: :data:`OUTPUT_GENE_COUNT`.
    output_genes: list[int] = field(default_factory=list)

    #: One route selector per family. Fixed length; see :data:`ROUTE_GENE_COUNT`.
    route_genes: list[int] = field(default_factory=list)

    #: One switch per bridge kind; 0 = off. See :data:`BRIDGE_GENE_COUNT`.
    bridge_genes: list[int] = field(default_factory=list)

    #: The master seed this genome was grown from, if any.  Mutation and
    #: crossover clear it, because the result is no longer reachable from a
    #: single integer -- that is exactly why save/load exists.
    seed: int | None = None

    #: Free-form provenance, e.g. ``{'parents': [...], 'op': 'crossover'}``.
    lineage: dict = field(default_factory=dict)

    #: Fingerprint of the GenePool this genome was last expressed with,
    #: ``{'id': ..., 'genes': n}``. The genes index the pool, so the same
    #: genome under another pool builds a different network; this is how
    #: that gets noticed. Not a gene: it never changes the network.
    pool: dict | None = None

    #: The operator type each cell was last built as. Used only when the
    #: genome meets a DIFFERENT pool: cells are then resolved by name before
    #: falling back to the index. Dropped by mutate/crossover/resize, whose
    #: genes no longer match it; re-recorded on the next build.
    types: list | None = None

    # -- construction -------------------------------------------------------

    @classmethod
    def from_seed(cls, seed: int, node_count: int) -> 'DNA':
        """Grow a genome from a master seed.

        Genes are drawn from a private :class:`random.Random` rather than the
        module-level generator, so building a genome never disturbs (or is
        disturbed by) any other random consumer in the TouchDesigner process.
        """
        node_count = max(0, int(node_count))
        rng = random.Random(seed)
        return cls(
            function_genes=[rng.randint(0, GENE_MAX) for _ in range(node_count)],
            topology_genes=[rng.randint(0, GENE_MAX) for _ in range(node_count)],
            metric_genes=[rng.random() for _ in range(node_count)],
            output_genes=[rng.randint(0, GENE_MAX) for _ in range(OUTPUT_GENE_COUNT)],
            route_genes=[rng.randint(0, GENE_MAX) for _ in range(ROUTE_GENE_COUNT)],
            # Off, and drawn from nothing: a seed must grow the network it grew in v2.
            bridge_genes=[0] * BRIDGE_GENE_COUNT,
            seed=seed,
            lineage={'op': 'seed', 'seed': seed, 'node_count': node_count},
        )

    # -- protocol -----------------------------------------------------------

    def __len__(self) -> int:
        return len(self.function_genes)

    def __repr__(self) -> str:
        origin = f'seed={self.seed}' if self.seed is not None else self.lineage.get('op', 'derived')
        return f'<DNA cells={len(self)} {origin}>'

    def validate(self) -> None:
        """Raise :class:`ValueError` if the gene arrays are inconsistent."""
        lengths = {
            'function_genes': len(self.function_genes),
            'topology_genes': len(self.topology_genes),
            'metric_genes': len(self.metric_genes),
        }
        if len(set(lengths.values())) > 1:
            raise ValueError(f'DNA gene arrays must be equal length, got {lengths}')
        for gene in (self.function_genes + self.topology_genes
                     + self.output_genes + self.route_genes + self.bridge_genes):
            if not isinstance(gene, int) or gene < 0:
                raise ValueError(f'structural genes must be non-negative ints, got {gene!r}')
        if self.bridge_genes and len(self.bridge_genes) != BRIDGE_GENE_COUNT:
            raise ValueError(
                f'expected {BRIDGE_GENE_COUNT} bridge genes, got {len(self.bridge_genes)}')
        if self.output_genes and len(self.output_genes) != OUTPUT_GENE_COUNT:
            raise ValueError(
                f'expected {OUTPUT_GENE_COUNT} output genes, got {len(self.output_genes)}')
        if self.route_genes and len(self.route_genes) != ROUTE_GENE_COUNT:
            raise ValueError(
                f'expected {ROUTE_GENE_COUNT} route genes, got {len(self.route_genes)}')
        for gene in self.metric_genes:
            if not isinstance(gene, (int, float)) or not 0.0 <= gene < 1.0:
                raise ValueError(f'metric genes must lie in [0.0, 1.0), got {gene!r}')

    def copy(self) -> 'DNA':
        return DNA(
            function_genes=list(self.function_genes),
            topology_genes=list(self.topology_genes),
            metric_genes=list(self.metric_genes),
            output_genes=list(self.output_genes),
            route_genes=list(self.route_genes),
            bridge_genes=list(self.bridge_genes),
            seed=self.seed,
            lineage=dict(self.lineage),
            pool=dict(self.pool) if self.pool else None,
            types=list(self.types) if self.types else None,
        )

    # -- evolution ----------------------------------------------------------

    def mutate(
        self,
        rate: float = 0.1,
        seed: int | None = None,
        *,
        metric_drift: float = 0.25,
        mutate_function: bool = True,
        mutate_topology: bool = True,
        mutate_metrics: bool = True,
        mutate_outputs: bool = True,
    ) -> 'DNA':
        """Return a mutated copy.  The receiver is left untouched.

        ``rate`` is the per-gene probability of mutation.  Structural genes
        (function, topology) are *replaced* when they mutate, because there is
        no meaningful notion of a "nearby" operator type or wiring choice --
        gene 41 and gene 42 may select completely unrelated nodes.  Metric
        genes instead *drift* by up to ``metric_drift``, so parameter values
        can be tuned in small steps, which is what makes hill-climbing on a
        genome work at all.
        """
        rate = min(1.0, max(0.0, float(rate)))
        rng = random.Random(seed if seed is not None else random.randint(0, GENE_MAX))
        child = self.copy()

        if mutate_function:
            for i in range(len(child.function_genes)):
                if rng.random() < rate:
                    child.function_genes[i] = rng.randint(0, GENE_MAX)

        if mutate_topology:
            for i in range(len(child.topology_genes)):
                if rng.random() < rate:
                    child.topology_genes[i] = rng.randint(0, GENE_MAX)

        if mutate_outputs:
            # Re-pointing the output is the single highest-leverage mutation in
            # CGP: it can swap in a whole sub-graph that was until now neutral,
            # without touching a single wire.
            for i in range(len(child.output_genes)):
                if rng.random() < rate:
                    child.output_genes[i] = rng.randint(0, GENE_MAX)
            # A route mutation is as consequential as an output mutation: it can
            # swap a lit render for raw point data without touching a wire.
            for i in range(len(child.route_genes)):
                if rng.random() < rate:
                    child.route_genes[i] = rng.randint(0, GENE_MAX)

        if mutate_metrics:
            for i in range(len(child.metric_genes)):
                if rng.random() < rate:
                    drifted = child.metric_genes[i] + rng.uniform(-metric_drift, metric_drift)
                    # Reflect at the boundaries rather than wrapping: wrapping
                    # makes 0.99 and 0.01 neighbours, which destroys locality.
                    if drifted < 0.0:
                        drifted = -drifted
                    if drifted >= 1.0:
                        drifted = max(0.0, 2.0 - drifted - 1e-9)
                    child.metric_genes[i] = drifted

        if mutate_outputs:
            # LAST, after every older draw, so a seeded mutation still changes
            # the v2 genes exactly as v2 did. Never 0: 0 means "never mutated,
            # off"; a mutated gene is on with probability Bridgechance.
            child.bridge_genes = child._padded_bridges()
            for i in range(BRIDGE_GENE_COUNT):
                if rng.random() < rate:
                    child.bridge_genes[i] = rng.randint(1, GENE_MAX)

        child.seed = None
        child.types = None
        child.lineage = {'op': 'mutate', 'rate': rate, 'parent': self.lineage.get('op'),
                         'parent_seed': self.seed}
        return child

    def crossover(
        self,
        other: 'DNA',
        seed: int | None = None,
        mode: str = 'uniform',
    ) -> 'DNA':
        """Recombine two genomes into a child.

        ``mode`` is ``'uniform'`` (each gene independently from either parent),
        ``'single_point'`` (one cut, prefix from self, suffix from other) or
        ``'two_point'``.  If the parents differ in length the child takes the
        shorter length -- truncating is the only recombination that keeps every
        gene index meaning the same thing in both parents.
        """
        if mode not in ('uniform', 'single_point', 'two_point'):
            raise ValueError(f'unknown crossover mode {mode!r}')

        rng = random.Random(seed if seed is not None else random.randint(0, GENE_MAX))
        n = min(len(self), len(other))

        if mode == 'uniform':
            picks = [rng.random() < 0.5 for _ in range(n)]
        elif mode == 'single_point':
            cut = rng.randint(0, n)
            picks = [i < cut for i in range(n)]
        else:
            a, b = sorted((rng.randint(0, n), rng.randint(0, n)))
            picks = [not (a <= i < b) for i in range(n)]

        def blend(mine: list, theirs: list) -> list:
            return [mine[i] if picks[i] else theirs[i] for i in range(n)]

        out_picks = [rng.random() < 0.5 for _ in range(OUTPUT_GENE_COUNT)]
        mine_out = self._padded_outputs()
        theirs_out = other._padded_outputs()

        child = DNA(
            function_genes=blend(self.function_genes, other.function_genes),
            topology_genes=blend(self.topology_genes, other.topology_genes),
            metric_genes=blend(self.metric_genes, other.metric_genes),
            output_genes=[mine_out[i] if out_picks[i] else theirs_out[i]
                          for i in range(OUTPUT_GENE_COUNT)],
            route_genes=[self._padded_routes()[i] if rng.random() < 0.5
                         else other._padded_routes()[i]
                         for i in range(ROUTE_GENE_COUNT)],
            # Evaluated after route_genes, so its draws come last.
            bridge_genes=[self._padded_bridges()[i] if rng.random() < 0.5
                          else other._padded_bridges()[i]
                          for i in range(BRIDGE_GENE_COUNT)],
            seed=None,
            # Only certain if both parents were grown from the same pool.
            pool=dict(self.pool) if self.pool and self.pool == other.pool else None,
            lineage={'op': 'crossover', 'mode': mode,
                     'parents': [self.seed, other.seed]},
        )
        return child

    def resize(self, node_count: int, seed: int | None = None) -> 'DNA':
        """Return a copy grown or truncated to ``node_count`` cells.

        Growing appends fresh genes; the existing prefix is preserved, so a
        genome you like keeps producing the same sub-network when you ask for
        more nodes.
        """
        node_count = max(0, int(node_count))
        rng = random.Random(seed if seed is not None else random.randint(0, GENE_MAX))
        child = self.copy()
        while len(child.function_genes) < node_count:
            child.function_genes.append(rng.randint(0, GENE_MAX))
            child.topology_genes.append(rng.randint(0, GENE_MAX))
            child.metric_genes.append(rng.random())
        child.output_genes = child._padded_outputs()
        child.route_genes = child._padded_routes()
        child.bridge_genes = child._padded_bridges()
        del child.function_genes[node_count:]
        del child.topology_genes[node_count:]
        del child.metric_genes[node_count:]
        child.seed = None
        child.types = None
        child.lineage = {'op': 'resize', 'node_count': node_count, 'parent_seed': self.seed}
        return child

    def _padded_outputs(self) -> list[int]:
        """Output genes, topped up if this genome predates them."""
        genes = list(self.output_genes)
        while len(genes) < OUTPUT_GENE_COUNT:
            genes.append(mix64(self.seed or 0, 'output', len(genes)) % GENE_MAX)
        return genes[:OUTPUT_GENE_COUNT]

    def _padded_routes(self) -> list[int]:
        """Route genes, topped up if this genome predates them."""
        genes = list(self.route_genes)
        while len(genes) < ROUTE_GENE_COUNT:
            genes.append(mix64(self.seed or 0, 'route', len(genes)) % GENE_MAX)
        return genes[:ROUTE_GENE_COUNT]

    def same_genes(self, other: 'DNA') -> bool:
        """True when both genomes build the same network (ignores provenance)."""
        keys = ('function_genes', 'topology_genes', 'metric_genes',
                'output_genes', 'route_genes', 'bridge_genes')
        mine, theirs = self.to_dict(), other.to_dict()
        return all(mine[k] == theirs[k] for k in keys)

    def _padded_bridges(self) -> list[int]:
        """Bridge genes, topped up with 0 (off) if this genome predates them."""
        genes = list(self.bridge_genes) + [0] * BRIDGE_GENE_COUNT
        return genes[:BRIDGE_GENE_COUNT]

    def bridge_gene(self, index: int) -> int:
        """Bridge switch ``index``: 0 = off, anything else = mutated on."""
        return self._padded_bridges()[index % BRIDGE_GENE_COUNT]

    def output_gene(self, index: int) -> int:
        """Output selector ``index``, tolerating genomes without them."""
        return self._padded_outputs()[index % OUTPUT_GENE_COUNT]

    def route_gene(self, index: int) -> int:
        """Route selector ``index``, tolerating genomes without them."""
        return self._padded_routes()[index % ROUTE_GENE_COUNT]

    # -- serialisation ------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            'format': DNA_FORMAT_VERSION,
            'seed': self.seed,
            'cells': len(self),
            'lineage': self.lineage,
            'function_genes': list(self.function_genes),
            'topology_genes': list(self.topology_genes),
            'metric_genes': list(self.metric_genes),
            'output_genes': self._padded_outputs(),
            'route_genes': self._padded_routes(),
            'bridge_genes': self._padded_bridges(),
            'pool': self.pool,
            'types': self.types,
        }

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: dict) -> 'DNA':
        fmt = data.get('format', 1)
        if fmt > DNA_FORMAT_VERSION:
            raise ValueError(
                f'DNA was written by a newer Embryo (format {fmt}, this build reads '
                f'{DNA_FORMAT_VERSION})'
            )
        dna = cls(
            function_genes=[int(g) for g in data.get('function_genes', [])],
            topology_genes=[int(g) for g in data.get('topology_genes', [])],
            metric_genes=[float(g) for g in data.get('metric_genes', [])],
            # Format 2 and earlier had no output genes; derive them so an older
            # saved genome still loads and still selects something stable.
            output_genes=[int(g) for g in data.get('output_genes', [])],
            route_genes=[int(g) for g in data.get('route_genes', [])],
            bridge_genes=[int(g) for g in data.get('bridge_genes', [])],
            seed=data.get('seed'),
            lineage=data.get('lineage', {}) or {},
            pool=data.get('pool') or None,
            types=data.get('types') or None,
        )
        # Pad or trim to fixed length: older files have fewer or none. A file
        # from before bridges loads with every bridge OFF, so it looks as it did.
        dna.output_genes = dna._padded_outputs()
        dna.route_genes = dna._padded_routes()
        dna.bridge_genes = dna._padded_bridges()
        dna.validate()
        return dna

    @classmethod
    def from_json(cls, text: str) -> 'DNA':
        return cls.from_dict(json.loads(text))


def next_generation(population: list, scores: list, rate: float,
                    rng: random.Random | None = None, tournament: int = 3) -> tuple:
    """Breed the next population: (genomes, scores) with unknown scores as None.

    The best genome passes through unchanged and keeps its score (elitism: a
    run never ends worse than it started). Every other child crosses two
    parents, each the winner of a small tournament, then mutates by ``rate``.
    Tournaments rather than "breed the top two" keep weaker but different
    genomes in play, which is what stops a population collapsing onto one look.
    """
    rng = rng or random.Random()
    ranked = [s if s is not None else float('-inf') for s in scores]
    best = max(range(len(population)), key=ranked.__getitem__)
    size = min(max(2, tournament), len(population))

    def pick() -> int:
        return max(rng.sample(range(len(population)), size), key=ranked.__getitem__)

    children = [population[best]]
    while len(children) < len(population):
        a = pick()
        b = pick()
        for _ in range(3):              # a parent crossed with itself is just a mutation
            if b != a:
                break
            b = pick()
        child = population[a].crossover(population[b], seed=rng.randint(0, GENE_MAX))
        children.append(child.mutate(rate, seed=rng.randint(0, GENE_MAX)))
    return children, [scores[best]] + [None] * (len(population) - 1)
