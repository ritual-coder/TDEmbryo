"""EmbryoEngine: the TouchDesigner extension surface.

This class owns the lifecycle and the COMP-facing API.  All of the actual
work lives in :mod:`.genepool`, :mod:`.builder` and :mod:`.metrics`; the engine
reads parameters, sequences the passes, and exposes evolution and persistence.

Parameters read from the owner COMP, each optional:

===================  =========================================================
``Seed``             master seed for :meth:`GenerateNetwork`
``Nodecount``        how many cells to grow
``Genepool``         name of the COMP to read the vocabulary from
``Assignmetrics``    toggle: apply metric genes to parameters
``Optionalinputs``   0-1: chance a zero-input filter still gets wired
``Chopdrive``        0-1: share of mutated parameters driven by the CHOP chain
``Maxanimated``      cap on how many nodes may be animated (0 = no cap)
``Levelsback``       how far back a node may reach for inputs (0 = unlimited)
``Outputmode``       'converge' (merge every loose end) or 'select' (output gene)
``Familymode``       'render' | 'convert' | 'separate' -- how non-TOP families
                     reach the single output
``Removedead``       toggle: delete neutral genes instead of leaving them inert
``Evolvesteps``      how many hill-climbing steps Evolve() takes
``Metricrange``      symmetric bound on mutated parameter values (the original
                     engine's Interval, default 10)
``Variantcount``     how many variants a Variants pulse grows
``Variantrate``      mutation rate for variants; 0 = independent random seeds
``Pick``             which variant PickVariant keeps (and Breed's first parent)
``Pick2``            Breed's second parent
``Debug``            toggle: print progress to the textport
``Dnafile``          default path for :meth:`SaveDNA` / :meth:`LoadDNA`
===================  =========================================================
"""

from __future__ import annotations

import json
import random
import time
from contextlib import contextmanager
from pathlib import Path

import td

from . import config
from .builder import BuildStats, GraphBuilder
from .dna import DNA, MODULATION_STYLE, next_generation
from .fitness import Fitness
from .genepool import GenePool
from .log import Log
from .metrics import MetricAssigner
from .variants import VariantBrowser


class EmbryoEngine:
    """Cartesian Genetic Programming over a live TouchDesigner network."""

    def __init__(self, ownerComp):
        self.ownerComp = ownerComp
        self.log = Log(enabled=bool(self._par('Debug', config.DEFAULT_DEBUG)))
        self.pool = GenePool(self.log)
        self.builder = GraphBuilder(ownerComp, self.pool, self.log)
        self.metrics = MetricAssigner(self.log)
        self.fitness = Fitness(self.log)
        self.variants = VariantBrowser(self)
        self.dna: DNA | None = None
        self.stats = BuildStats()
        #: >0 while a batch (Variants, Evolve, RankSeeds) or Back runs: their
        #: inner builds must not each become a history step.
        self._history_paused = 0
        #: Increments every build; a pending cook watch for an older one is dropped.
        self._build_id = 0
        #: >0 while Evolve scores stills: Chopdrive is treated as 0 WITHOUT
        #: touching the user's parameter (a re-init mid-run left it at 0).
        self._still = 0
        #: State of a running asynchronous Evolve (StartEvolve), else None.
        self._evo = None
        self._evo_token = 0
        #: What the last asynchronous Evolve did.
        self.evolve_result = None

    # ------------------------------------------------------------------
    # Promoted properties
    # ------------------------------------------------------------------

    @property
    def Dna(self) -> DNA | None:
        """The genome currently expressed in the network, if any.

        Falls back to the genome stored in the ``dna`` DAT, so reopening the
        project -- or any extension re-init -- resumes with the genome that is
        actually on screen rather than silently starting over from ``Seed``.
        """
        if self.dna is None:
            self.dna = self._read_stored_dna()
        return self.dna

    @property
    def OutputResolution(self) -> tuple:
        """(width, height) from the Outputres parameter, read live.

        Read from the parameter, not from the last build: Variants sizes its
        thumbnails BEFORE its first build, and a cached value was one change
        behind (720x1280 requested, thumbs still 16:9).
        """
        return tuple(max(16, min(8192, int(self._par(name, default))))
                     for name, default in zip(('Outputresw', 'Outputresh'),
                                              config.OUTPUT_RESOLUTION))

    @property
    def Stats(self) -> BuildStats:
        """What the last build did."""
        return self.stats

    @property
    def Out(self):
        """THE output: the single TOP everything converges into."""
        return self.ownerComp.op(config.FINAL_OUT_NAME)

    @property
    def Stages(self) -> dict:
        """``family -> chain-end operator`` for the intermediate per-family
        nulls.  Useful for inspection; :attr:`Out` is the actual result."""
        found = {}
        for family in config.CONVERGE_FAMILIES:
            node = self.ownerComp.op(f'{config.STAGE_PREFIX}_{family}')
            if node is not None:
                found[family] = node
        return found

    # ------------------------------------------------------------------
    # Primary API
    # ------------------------------------------------------------------

    def GenerateNetwork(self, seed=None, node_count=None, custom_op_pool=None) -> DNA:
        """Grow a genome from ``seed`` and express it.

        Both arguments fall back to the owner COMP's ``Seed`` and ``Nodecount``
        parameters, so this can be driven from a button with no arguments at
        all, or called directly from script with explicit values.
        """
        if seed is None:
            seed = int(self._par('Seed', 0))
        if node_count is None:
            node_count = int(self._par('Nodecount', config.DEFAULT_NODE_COUNT))

        dna = DNA.from_seed(int(seed), int(node_count))
        return self.Express(dna, custom_op_pool=custom_op_pool)

    def Express(self, dna: DNA, custom_op_pool=None) -> DNA:
        """Build the network described by ``dna``.

        This is the single path every other entry point funnels through, so
        cooking suspension, undo grouping and timing are handled in one place.
        """
        dna.validate()
        self.log.enabled = bool(self._par('Debug', config.DEFAULT_DEBUG))
        self.log.reset()
        self.builder.optional_input_chance = min(1.0, max(0.0, float(
            self._par('Optionalinputs', config.DEFAULT_OPTIONAL_INPUT_CHANCE))))
        self.builder.levels_back = max(0, int(
            self._par('Levelsback', config.DEFAULT_LEVELS_BACK)))
        mode = str(self._par('Outputmode', config.DEFAULT_OUTPUT_MODE)).strip().lower()
        if mode not in (config.OUTPUT_MODE_CONVERGE, config.OUTPUT_MODE_SELECT):
            self.log.warn(f"Unknown Outputmode {mode!r}; using "
                          f"'{config.DEFAULT_OUTPUT_MODE}'.", once=True)
            mode = config.DEFAULT_OUTPUT_MODE
        self.builder.output_mode = mode
        self.builder.remove_dead = bool(
            self._par('Removedead', config.DEFAULT_REMOVE_DEAD))
        family = str(self._par('Familymode', config.DEFAULT_FAMILY_MODE)).strip().lower()
        if family not in (config.FAMILY_MODE_SEPARATE, config.FAMILY_MODE_RENDER,
                          config.FAMILY_MODE_CONVERT):
            self.log.warn(f"Unknown Familymode {family!r}; using "
                          f"'{config.DEFAULT_FAMILY_MODE}'.", once=True)
            family = config.DEFAULT_FAMILY_MODE
        self.builder.family_mode = family
        # Chopdrive 0 means a still image, so the geometry spin stops too --
        # otherwise Evolve's freeze still scores a turning render.
        self.builder.animate = (not self._still and
                                float(self._par('Chopdrive', config.DEFAULT_CHOP_DRIVE)) > 0.0)
        self.builder.drive_source = self._drive_source()
        self.builder.sources = self._sources()
        self.builder.knob_count = max(0, min(config.KNOB_COUNT, int(self._par('Knobcount', 0))))
        self.builder.styled = bool(dna.bridge_gene(MODULATION_STYLE))
        self.builder.output_resolution = self.OutputResolution
        self.builder.bridge_chance = min(1.0, max(0.0, float(
            self._par('Bridgechance', config.DEFAULT_BRIDGE_CHANCE))))
        self.metrics.par_range = abs(float(
            self._par('Metricrange', config.DEFAULT_METRIC_RANGE)))

        started = time.perf_counter()
        with self._build_context('Embryo Generate'):
            self._resolve_pool(custom_op_pool)
            self.pool.characterise(self.ownerComp)
            fingerprint = self.pool.fingerprint()
            if dna.pool and dna.pool.get('id') != fingerprint['id']:
                # The genes index the pool: same genome, other pool, other network.
                then, now = dna.pool.get('genes'), fingerprint['genes']
                change = (f'{then} genes then, {now} now' if then != now else
                          'same size, but its operators or their settings changed')
                self.log.warn(f'This genome was grown with a different GenePool '
                              f'({change}): it builds, but not the network it was saved with.')
            # Another pool: resolve cells by the type they were built as.
            self.builder.resolve_types = (
                dna.types if dna.types and dna.pool and dna.pool.get('id') != fingerprint['id']
                else None)
            dna.pool = fingerprint
            self.stats = self.builder.build(dna)
            dna.types = self.builder.built_types

            # Which cells actually feed the result, and what to do with the
            # rest. Runs before metrics so neutral genes are neither tuned nor
            # animated -- and before finalize, whose nodes are always active.
            if self.builder.output_mode == config.OUTPUT_MODE_SELECT:
                self.builder.mark_active(self.builder.stages)
                self.stats.pruned = self.builder.prune()

            if self._par('Assignmetrics', config.DEFAULT_ASSIGN_METRICS):
                self.metrics.apply(self.builder.cells)
            else:
                self.log.info('Metric assignment disabled; parameters left at defaults.')

            # Only now is the genome fully expressed -- structure AND
            # parameters. The output stage frames its camera from the
            # geometry's measured bounds, so it has to run after the metric
            # genes have had their say, or it frames a shape that no longer
            # exists.
            self.builder.finalize(self.builder.stages, dna)

            # And only now does the drive CHOP exist, so this is where a share
            # of those constants becomes CHOP-driven. Doing it earlier would
            # write expressions pointing at an operator that is not there yet.
            if self._par('Assignmetrics', config.DEFAULT_ASSIGN_METRICS):
                self._bind_modulation(dna.bridge_gene(MODULATION_STYLE))

            # Anything that still cannot cook gets bypassed rather than left
            # red. Runs last, so it judges the finished network.
            self.builder.heal()
            self.builder.relayout()

        previous = self.Dna      # rehydrates from the DAT after a re-init
        if (not self._history_paused and previous is not None
                and not previous.same_genes(dna)):
            self._push_history(previous)
        self.dna = dna
        self._store_dna(dna)
        self._schedule_cook_watch()
        elapsed = (time.perf_counter() - started) * 1000.0
        self.log.info(f'Done in {elapsed:.0f} ms -- {self.stats.summary()}')
        return dna

    def ClearNetwork(self) -> int:
        """Destroy every generated operator.  Returns how many were removed."""
        self.log.enabled = bool(self._par('Debug', config.DEFAULT_DEBUG))
        with self._build_context('Embryo Clear'):
            removed = self.builder.clear()
        self.dna = None
        stored = self._dna_dat(create=False)
        if stored is not None:
            stored.text = ''
        self.stats = BuildStats(cleared=removed)
        return removed

    def BuildPoolFromCOMP(self, comp_name: str | None = None) -> bool:
        """Read the operator vocabulary from a COMP's immediate children."""
        if comp_name is None:
            comp_name = str(self._par('Genepool', config.DEFAULT_GENEPOOL_COMP))
        return self.pool.load_from_comp(self.ownerComp, comp_name)

    def next_seed(self) -> int:
        """A fresh master seed, without touching the Seed parameter."""
        par = self.ownerComp.par['Seed']
        low, high = 0, 9999
        if par is not None:
            try:
                low, high = int(par.normMin), int(par.normMax)
            except Exception:
                pass
        return random.randint(low, max(low, high))

    def Variants(self, count: int | None = None, rate: float | None = None) -> list:
        """Grow several genomes and show them side by side in a grid.

        This is the part of the loop that fitness cannot do: a person looking.
        Returns ``[(index, score), ...]``; the grid is the ``embryoVariants``
        TOP, and ``PickVariant`` keeps one.
        """
        if count is None:
            count = int(self._par('Variantcount', config.DEFAULT_VARIANT_COUNT))
        if rate is None:
            rate = float(self._par('Variantrate', config.DEFAULT_VARIANT_RATE))
        node_count = int(self._par('Nodecount', config.DEFAULT_NODE_COUNT))
        with self._one_history_step():
            return self.variants.build(count, self.Dna, rate, node_count)

    def PickVariant(self, index: int | None = None) -> DNA | None:
        """Keep one variant: it becomes the current genome."""
        if index is None:
            index = int(self._par('Pick', 0))
        return self.variants.pick(index)

    def Breed(self, first: int | None = None, second: int | None = None) -> DNA | None:
        """Cross two variants (Pick and Pick2): the child becomes current."""
        if first is None:
            first = int(self._par('Pick', 0))
        if second is None:
            second = int(self._par('Pick2', 1))
        return self.variants.breed(first, second)

    @property
    def VariantGrid(self):
        """The thumbnail grid TOP, if it has been built.

        It lives inside the browser's base COMP, not next to the genome.
        """
        home = self.ownerComp.op(config.VARIANT_BASE)
        return home.op(config.VARIANT_GRID) if home is not None else None

    def RandomSeed(self, express: bool = True) -> int:
        """Roll a new master seed and grow it.

        Rolling and generating are one gesture in practice -- nobody sets a
        random seed in order to look at the number.
        """
        seed = self.next_seed()
        par = self.ownerComp.par['Seed']
        if par is not None:
            par.val = seed
        self.log.info(f'Random seed: {seed}.')
        if express:
            self.GenerateNetwork(seed)
        return seed

    def Regenerate(self) -> DNA:
        """Re-express the current genome, or grow a fresh one if there is none.

        Useful after editing the GenePool COMP: same DNA, new vocabulary.
        """
        if self.Dna is None:
            return self.GenerateNetwork()
        return self.Express(self.dna)

    # ------------------------------------------------------------------
    # Evolution
    # ------------------------------------------------------------------

    def Mutate(self, rate: float = 0.1, seed: int | None = None,
               express: bool = True, **kwargs) -> DNA:
        """Mutate the current genome.  Grows one first if none is loaded.

        Extra keyword arguments pass through to :meth:`DNA.mutate`, so you can
        hold part of the genome still -- ``Mutate(0.2, mutate_topology=False)``
        explores parameter space without rewiring anything.
        """
        if self.Dna is None:
            self.GenerateNetwork()
        child = self.dna.mutate(rate, seed=seed, **kwargs)
        return self.Express(child) if express else child

    def Crossover(self, other, seed: int | None = None, mode: str = 'uniform',
                  express: bool = True) -> DNA:
        """Recombine the current genome with ``other``.

        ``other`` may be a :class:`~embryo.dna.DNA`, a JSON string, a dict, a
        DAT, or a path to a saved genome -- whatever is nearest to hand.
        """
        if self.Dna is None:
            self.GenerateNetwork()
        partner = self._coerce_dna(other)
        child = self.dna.crossover(partner, seed=seed, mode=mode)
        return self.Express(child) if express else child

    def Resize(self, node_count: int, seed: int | None = None,
               express: bool = True) -> DNA:
        """Grow or trim the genome, preserving the genes it already has."""
        if self.Dna is None:
            return self.GenerateNetwork(node_count=node_count)
        child = self.dna.resize(node_count, seed=seed)
        return self.Express(child) if express else child

    # ------------------------------------------------------------------
    # Fitness
    # ------------------------------------------------------------------

    def Score(self, top=None) -> dict:
        """Measure the current output.  Returns metrics plus a ``score``.

        Nothing here knows what a good image is; it knows what an empty one
        looks like. That turns out to carry most of the signal, because the
        failure mode of a generative graph is a flat field rather than a bad
        composition.
        """
        target = top if top is not None else self.Out
        if target is None:
            return self.fitness._empty('no output to score')
        weights = {key: max(0.0, float(self._par('W' + key, value)))
                   for key, value in config.FITNESS_WEIGHTS.items()}
        if not sum(weights.values()):
            self.log.warn('Every score weight is 0; using the default weights.', once=True)
            weights = dict(config.FITNESS_WEIGHTS)
        self.fitness.weights = weights
        return self.fitness.measure(target)

    def ScoreGenome(self, dna) -> dict:
        """Express a genome and score the result."""
        self.Express(self._coerce_dna(dna))
        return self.Score()

    def RankSeeds(self, seeds, node_count: int | None = None) -> list:
        """Score a range of seeds, best first; one history step."""
        with self._one_history_step():
            return self._rank_seeds(seeds, node_count)

    def _rank_seeds(self, seeds, node_count: int | None = None) -> list:
        """Score a range of seeds, best first.

        ``RankSeeds(range(1, 40))`` is the cheapest way to find the handful of
        seeds worth looking at instead of clicking through them.
        """
        if node_count is None:
            node_count = int(self._par('Nodecount', config.DEFAULT_NODE_COUNT))
        was_muted = self.log.muted
        self.log.muted = True
        results = []
        try:
            for seed in seeds:
                self.GenerateNetwork(seed, node_count)
                metrics = self.Score()
                results.append((seed, metrics['score'], metrics))
        finally:
            self.log.muted = was_muted
        results.sort(key=lambda row: row[1], reverse=True)
        if results:
            # Leave the WINNER expressed. Without this the network shows
            # whichever seed happened to be iterated last, which is almost
            # never the one you just asked it to find.
            self.GenerateNetwork(results[0][0], node_count)
            self.log.info(f'Ranked {len(results)} seed(s); best {results[0][0]} '
                          f'at {results[0][1]:.3f} (now expressed).')
        else:
            self.log.info('Nothing ranked.')
        return results

    def Evolve(self, generations: int | None = None, rate: float | None = None) -> dict:
        """Hill climb from the current genome; one history step."""
        with self._one_history_step():
            return self._evolve(generations, rate)

    def _evolve(self, generations: int | None = None, rate: float | None = None) -> dict:
        """Hill climb from the current genome: mutate, score, keep improvements.

        The animation is frozen while this runs (see the Chopdrive handling
        below) so that two genomes are compared on their structure rather than
        on where the CHOP happened to be that frame.

        The two output modes want DIFFERENT mutation rates, and not the way
        you would guess. Measured over three seeds, 15 steps: at rate 0.10
        converge gained +0.515 and select only +0.225 -- converge climbs
        FASTER at the same rate, because most of select's mutations are
        neutral and simply never reach the score. Raise select to 0.25-0.50
        and it matches (+0.559, +0.592). Neutral drift is a long-run escape
        from local optima, not a short-climb accelerator, and it costs
        mutation rate to pay for.

        Use converge with ``Mutaterate`` around 0.1, or select with 0.3-0.5.
        """
        if generations is None:
            generations = int(self._par('Evolvesteps', config.DEFAULT_EVOLVE_STEPS))
        if rate is None:
            rate = float(self._par('Mutaterate', 0.15))

        if self.Dna is None:
            self.GenerateNetwork()

        was_muted = self.log.muted
        self.log.muted = True

        # Freeze the animation for the duration. Measured with Chopdrive at
        # 0.35, the same network scores anywhere in 0.4330..0.4683 depending on
        # where the CHOP happens to be that frame -- a spread of 0.035. Compare
        # two genomes across that and the phase of the animation decides the
        # winner as often as the genome does.
        self._still += 1

        best = self.dna
        try:
            self.Express(best)          # re-express with animation frozen
            best_score = self.Score()['score']
            start_score = best_score
            history = [best_score]
            improved = 0
            for step in range(max(0, int(generations))):
                candidate = best.mutate(rate)
                self.Express(candidate)
                score = self.Score()['score']
                # A candidate that needed the cook guard is never kept.
                if score > best_score and not self.stats.slow:
                    best, best_score = candidate, score
                    improved += 1
                history.append(best_score)
        finally:
            self._still -= 1
            self.log.muted = was_muted

        # Re-express AFTER restoring the drive, so what you are left looking at
        # animates the way it will from now on. Always: skipping it would leave
        # the last REJECTED candidate as the current genome.
        self.Express(best)

        self.log.info(f'Evolve: {start_score:.3f} -> {best_score:.3f} '
                      f'over {generations} step(s), {improved} kept.')
        return {'start': start_score, 'best': best_score, 'improved': improved,
                'generations': generations, 'rate': rate,
                'history': history, 'dna': best}

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def SaveDNA(self, path=None, dat=None) -> str:
        """Write the current genome as JSON.

        With no arguments this writes a NEW file into the ``Dnafolder``
        directory every time, named for the timestamp and the genome, so a
        session leaves a library behind rather than one file overwritten over
        and over.  Pass ``path`` to write one specific file instead, or ``dat``
        to write into a DAT.  Returns the JSON either way, so it is also useful
        as a plain serialiser: ``text = ext.Embryo.SaveDNA()``.
        """
        if self.Dna is None:
            raise RuntimeError('No genome to save -- call GenerateNetwork first.')
        text = self.dna.to_json()

        if dat is not None:
            target = self._resolve_dat(dat)
            if target is None:
                raise ValueError(f'Could not resolve {dat!r} to a DAT.')
            target.text = text
            self.log.info(f'Genome saved to DAT {target.path}.')
            return text

        resolved = (Path(str(path)).expanduser() if path
                    else self._next_dna_path())
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(text, encoding='utf-8')
        self._remember_dna_file(resolved)
        self.log.info(f'Genome saved to {resolved}.')
        return text

    def LoadDNAInteractive(self, express: bool = True):
        """Ask for a genome file with a browser, then express it.

        This is what the Loaddna pulse runs.  ``LoadDNA`` itself stays silent
        and scriptable -- a modal dialog inside it would block every
        non-interactive caller, the test suite included.
        """
        chosen = self.ChooseDNAFile()
        if not chosen:
            self.log.info('Load cancelled; the network is unchanged.')
            return None
        return self.LoadDNA(path=chosen, express=express)

    def ChooseDNAFile(self):
        """Open TouchDesigner's file browser at the genome folder.

        Returns the chosen path, or None if the user cancelled or the dialog
        is unavailable (a headless or piped session has no UI to put it on).
        """
        start = self._dna_folder()
        try:
            start.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        try:
            chosen = td.ui.chooseFile(
                load=True, start=str(start),
                fileTypes=list(config.DNA_FILE_TYPES),
                title='Load Embryo genome')
        except Exception as exc:
            self.log.error('could not open the file browser', exc)
            return None
        return chosen or None

    def DNALibrary(self) -> list:
        """Every saved genome in the folder, newest first.

        Sorted by modification time, not by name: the -2/-3 suffix on two saves
        inside one second sorts *before* the plain name, so a name sort would
        report them in the wrong order.
        """
        folder = self._dna_folder()
        try:
            files = [f for f in folder.iterdir()
                     if f.suffix.lstrip('.') in config.DNA_FILE_TYPES]
        except Exception:
            return []
        def when(f):
            try:
                return f.stat().st_mtime
            except Exception:
                return 0.0
        return sorted(files, key=lambda f: (when(f), f.name), reverse=True)

    def LoadDNA(self, path=None, dat=None, text=None, express: bool = True) -> DNA:
        """Read a genome from a DAT, a file, or a JSON string, and express it."""
        if text is not None:
            dna = DNA.from_json(text)
        elif dat is not None:
            target = self._resolve_dat(dat)
            if target is None:
                raise ValueError(f'Could not resolve {dat!r} to a DAT.')
            dna = DNA.from_json(target.text)
        else:
            resolved = self._resolve_path(path)
            if resolved is None:
                raise FileNotFoundError('No genome file given: pass path= or set Dnafile.')
            if not resolved.exists():
                raise FileNotFoundError(f'No genome file at {resolved}.')
            dna = DNA.from_json(resolved.read_text(encoding='utf-8'))

        self.log.info(f'Loaded {dna!r}.')
        return self.Express(dna) if express else dna

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _bind_modulation(self, style_gene: int = 0) -> None:
        """Let the CHOP branch drive parameters throughout the network."""
        drive = self.ownerComp.op(config.DRIVE_CHOP)
        if drive is None:
            return
        try:
            channels = [c.name for c in drive.chans()]
        except Exception:
            channels = []
        if not channels:
            return
        fraction = 0.0 if self._still else min(1.0, max(0.0, float(
            self._par('Chopdrive', config.DEFAULT_CHOP_DRIVE))))

        # Everything the drive is built from is off limits: binding one of
        # those parameters back to the drive is a cook dependency loop.
        # Follow OP-reference parameters too, not just wires: a toptoCHOP's
        # `top` or a selectCHOP's `chops` is a dependency without a wire.
        upstream: set = set()
        stack = [drive]
        while stack and len(upstream) < 2000:
            node = stack.pop()
            try:
                sources = list(node.inputs)
            except Exception:
                continue
            for source in sources + self._referenced_ops(node):
                if source.id not in upstream:
                    upstream.add(source.id)
                    stack.append(source)

        max_nodes = max(0, int(self._par('Maxanimated', config.DEFAULT_MAX_ANIMATED)))
        self.metrics.bind_modulation(config.DRIVE_CHOP, channels, fraction,
                                     upstream, max_nodes, style_gene)

    def _drive_source(self):
        """The CHOP named by Drivechop, or None -- warning if it is unusable."""
        par = self.ownerComp.par['Drivechop']
        if par is None or not str(par.val).strip():
            return None
        try:
            source = par.eval()
        except Exception:
            source = None
        if source is None or not getattr(source, 'isCHOP', False):
            self.log.warn(f'Drivechop {par.val!r} is not a CHOP; driving without it.', once=True)
            return None
        if source.path.startswith(self.ownerComp.path + '/'):
            # Every build destroys the generated nodes, and an inner CHOP can
            # close a loop with the drive it feeds.
            self.log.warn('Drivechop must be outside the Embryo COMP; driving without it.',
                          once=True)
            return None
        return source

    def Bake(self, path=None):
        """Copy the expressed network into a standalone COMP and save it as .tox.

        Takes every generated operator except neutral genes (the dimmed,
        bypassed ones select mode leaves behind), their docked companions and
        the geometry COMP's children; copyOPs keeps the wires between them and
        their relative references (op('embryoDrive') ...) still resolve. The
        copy has no Embryo tags, no engine, and an out1 connector on embryoOut.
        Returns (comp, saved path).
        """
        gen = self.ownerComp.findChildren(tags=[config.EMBRYO_TAG], depth=1)
        if self.Out is None or not gen:
            raise RuntimeError('Nothing to bake -- generate a network first.')
        # Tolerance, not ==: TD stores colours at lower precision, so an exact
        # match missed all 11 neutral genes of a select-mode build in testing.
        def neutral(o):
            return all(abs(a - b) < 1e-3 for a, b in zip(o.color, config.INACTIVE_COLOR))
        keep = [o for o in gen if not neutral(o)]
        docked = [d for o in keep for d in o.docked if d not in keep]
        parent = self.ownerComp.parent()
        name, n = f'{self.ownerComp.name}_baked', 1
        while parent.op(name) is not None:
            n += 1
            name = f'{self.ownerComp.name}_baked{n}'
        comp = parent.create(td.baseCOMP, name)
        comp.nodeX, comp.nodeY = self.ownerComp.nodeX + 250, self.ownerComp.nodeY
        comp.copyOPs(keep + docked)
        for node in comp.findChildren(depth=1):
            for tag in list(node.tags):
                if tag == config.EMBRYO_TAG or tag.startswith(config.COMP_GENE_TAG):
                    node.tags.remove(tag)
        knobs = comp.op(config.DRIVE_KNOBS)
        if knobs is not None:
            # The knob channels read parent().par.KnobN: give the bake its own.
            page = comp.appendCustomPage('Knobs')
            for i in range(knobs.seq.const.numBlocks):
                par = page.appendFloat(f'Knob{i + 1}')[0]
                par.normMin, par.normMax = 0.0, 1.0
                par.default = 0.5
                par.val = self.ownerComp.par[f'Knob{i + 1}'].eval()
        out = comp.create(td.outTOP, 'out1')
        out.inputConnectors[0].connect(comp.op(config.FINAL_OUT_NAME))
        out.nodeX = comp.op(config.FINAL_OUT_NAME).nodeX + config.LAYOUT_COL_WIDTH
        out.nodeY = comp.op(config.FINAL_OUT_NAME).nodeY
        comp.par.opviewer = './' + config.FINAL_OUT_NAME
        comp.viewer = True
        comp.comment = f'Baked from {self.ownerComp.path}: {self.dna!r}'
        if path is None:
            folder = Path(td.project.folder) / config.BAKE_FOLDER
            folder.mkdir(parents=True, exist_ok=True)
            stem = self._next_dna_path().stem      # same timestamp + genome naming
            path = folder / f'{stem}.tox'
            serial = 2
            while path.exists():                   # two bakes in one second
                path = folder / f'{stem}-{serial}.tox'
                serial += 1
        # Stateful operators (an lfoCHOP accumulates its own phase, a feedbackTOP
        # its trail) start fresh in the copy, so without this the bake drifts
        # out of step with its source -- measured: lfo 5.02 vs 3.08, output
        # 0.014 -> 0.038 apart over 4 s. Reset both sides together, but TWO
        # FRAMES LATER: in the bake frame the source has already cooked and the
        # copy has not, and a reset then left them a frame apart (a sixth of a
        # cycle at 7 Hz). Reset once both are cooking, they matched to 1e-4.
        pairs = [(node.path, comp.op(node.name).path) for node in keep
                 if comp.op(node.name) is not None and node.par['resetpulse'] is not None]
        if pairs:
            td.run('\n'.join(f'op({a!r}).par.resetpulse.pulse(); op({b!r}).par.resetpulse.pulse()'
                             for a, b in pairs), delayFrames=2)
        resets = len(pairs)
        comp.save(str(path))
        self.log.info(f'Baked {len(keep)} operator(s) into {comp.path}, saved {path}'
                      + (f'; {resets} stateful operator(s) reset on both sides to stay in step.'
                         if resets else '.'))
        return comp, str(path)

    def _schedule_cook_watch(self) -> None:
        """With Maxcookms set, check per-frame cook cost once the build runs.

        A forced cook in the build frame measures nothing useful (it is a cold,
        inclusive cook, or a no-op that reads 0), so the network is pulled for
        a few frames first and judged on what it costs every frame after that.
        """
        self._build_id += 1
        budget = float(self._par('Maxcookms', 0.0))
        out = self.Out
        if budget <= 0 or out is None:
            return
        for i in range(config.COOK_WATCH_FRAMES):
            td.run(f'op({out.path!r}).cook(force=True)', delayFrames=i + 1)
        td.run(f'op({self.ownerComp.path!r}).ext.Embryo._CookWatch({self._build_id}, {budget})',
               delayFrames=config.COOK_WATCH_FRAMES + 1)

    def _CookWatch(self, build_id: int, budget: float) -> list:
        """Scheduled by _schedule_cook_watch; ignored if a newer build exists."""
        if build_id != self._build_id:
            return []
        return self.builder.watch_cook(budget)

    def _sources(self) -> list:
        """The operators named by Sources (space-separated), outside this COMP."""
        par = self.ownerComp.par['Sources']
        text = str(par.eval()).strip() if par is not None else ''
        found = []
        for name in text.split():
            source = self.ownerComp.parent().op(name) or td.op(name)
            if source is None:
                self.log.warn(f'Source {name!r} not found; skipping it.', once=True)
            elif getattr(source, 'family', None) not in config.SOURCE_SELECT or source.isCOMP:
                self.log.warn(f'Source {name!r} is not a TOP, CHOP, SOP, POP or DAT; '
                              f'skipping it.', once=True)
            elif source.path.startswith(self.ownerComp.path + '/'):
                self.log.warn(f'Source {name!r} must be outside the Embryo COMP; '
                              f'skipping it.', once=True)
            else:
                found.append(source)
        return found

    @staticmethod
    def _referenced_ops(node) -> list:
        """Operators a node reads through constant OP-type parameters."""
        found = []
        for par in node.pars():
            try:
                if not par.isOP or par.mode.name != 'CONSTANT' or not par.val:
                    continue
                target = par.eval()
            except Exception:
                continue    # an unresolvable reference is not a dependency
            found.extend(target if isinstance(target, (list, tuple)) else [target])
        return [t for t in found if t is not None]

    def _resolve_pool(self, custom_op_pool) -> None:
        """GenePool COMP wins; an explicit list is the fallback; the built-in
        default pool is the last resort."""
        comp_name = str(self._par('Genepool', config.DEFAULT_GENEPOOL_COMP))
        if self.pool.load_from_comp(self.ownerComp, comp_name):
            return
        if custom_op_pool and self.pool.load_from_list(custom_op_pool):
            return
        self.pool.load_default()

    def _par(self, name: str, default):
        """Read a parameter off the owner COMP, tolerating its absence."""
        par = getattr(self.ownerComp.par, name, None)
        if par is None:
            return default
        try:
            value = par.eval()
        except Exception:
            return default
        return default if value is None else value

    # ------------------------------------------------------------------
    # Evolve, spread over frames (the Evolve pulse)
    # ------------------------------------------------------------------

    def StartEvolve(self) -> None:
        """Hill climb one step every few frames; pulse again to stop.

        TD keeps drawing, and because time passes between samples the score can
        include MOTION (Motionweight): each candidate is sampled twice,
        EVOLVE_MOTION_GAP frames apart. At Motionweight 0 the animation is held
        still while scoring, as in the scripted Evolve(). One history step.
        """
        if self._evo is not None:
            self._evo['stop'] = True
            print('Embryo Evolve: stopping after this step; the best so far is kept.')
            return
        if self.Dna is None:
            self.GenerateNetwork()
        weight = min(1.0, max(0.0, float(self._par('Motionweight', 0.0))))
        self._evo_token += 1
        self._evo = evo = {
            'token': self._evo_token, 'start': self.dna, 'best': self.dna,
            'best_score': None, 'start_score': None, 'candidate': None,
            'step': 0, 'steps': max(0, int(self._par('Evolvesteps', config.DEFAULT_EVOLVE_STEPS))),
            'rate': float(self._par('Mutaterate', 0.15)), 'weight': weight,
            'still': weight == 0.0, 'kept': 0, 'history': [], 'stop': False,
            'sample': None, 'was_muted': self.log.muted, 'mode': 'hillclimb',
        }
        if str(self._par('Evolvemode', 'hillclimb')).strip().lower() == 'population':
            # Generation 1: your genome plus mutations of it, scored in turn.
            size = max(2, min(config.POPULATION_MAX, int(self._par('Population', 8))))
            evo['mode'] = 'population'
            evo['pop'] = [self.dna] + [self.dna.mutate(evo['rate']) for _ in range(size - 1)]
            evo['scores'] = [None] * size
            evo['index'] = 0
            evo['step'] = 1
        self._history_paused += 1
        self._still += self._evo['still']
        self.log.muted = True
        print(f'Embryo Evolve: '
              + (f'population {len(evo["pop"])} x {evo["steps"]} generation(s)'
                 if evo['mode'] == 'population' else f'{evo["steps"]} step(s)')
              + f', rate {evo["rate"]:g}, '
              f'motion weight {weight:g}'
              + (', scored by your Fitnesschop' if str(self._par('Fitnesschop', '') or '').strip()
                 else '') + '. Pulse Evolve again to stop.')
        self._evolve_express(self.dna)          # the starting point, scored first

    def _evolve_express(self, genome: DNA) -> None:
        self.Express(genome)
        self._evo['candidate'] = genome
        settle = config.EVOLVE_SETTLE_FRAMES
        if float(self._par('Maxcookms', 0.0)) > 0:
            settle = config.COOK_WATCH_FRAMES + 2        # let the cook watch judge it
        own = self._par('Fitnesschop', None)
        if getattr(own, 'isCHOP', False):
            # Pull it every frame while the candidate settles. Read only once,
            # a toptoCHOP (Download Type: Delayed) hands back the frame it saw
            # LAST time -- the previous candidate's -- and Evolve credited a
            # genome scoring 0.004 with 0.19 in testing.
            for i in range(settle):
                td.run(f'op({own.path!r}).cook(force=True)', delayFrames=i + 1)
        self._evolve_schedule('score', settle)

    def _evolve_schedule(self, phase: str, frames: int) -> None:
        td.run(f'op({self.ownerComp.path!r}).ext.Embryo._EvolveTick'
               f'({self._evo["token"]}, {phase!r})', delayFrames=frames)

    def _EvolveTick(self, token: int, phase: str) -> None:
        """Scheduled by the asynchronous Evolve; ignored once it is over."""
        evo = self._evo
        if evo is None or evo['token'] != token:
            return
        if self.dna is None or not self.dna.same_genes(evo['candidate']):
            print('Embryo Evolve: the network was changed by hand; stopping.')
            self._evolve_finish(aborted=True)
            return
        out = self.Out
        pixels = self.fitness._read(out) if out is not None else []
        if phase == 'score':
            metrics = self.Score()
            own = self._fitness_chop()
            evo['sample'] = (pixels, metrics['score'] if own is None else own)
            if evo['weight'] > 0 and pixels:
                self._evolve_schedule('motion', config.EVOLVE_MOTION_GAP)
                return
            self._evolve_judge(evo['sample'][1])
            return
        first, still_score = evo['sample']
        motion = 0.0
        if pixels and first:
            delta = sum(abs(a - b) for p, q in zip(first, pixels) for a, b in zip(p[:3], q[:3]))
            motion = min(1.0, delta / (3 * len(pixels)) / config.EVOLVE_MOTION_FULL)
        w = evo['weight']
        self._evolve_judge((1.0 - w) * still_score + w * motion)

    def _fitness_chop(self) -> float | None:
        """Fitnesschop's first channel, now: your own score, higher is better."""
        par = self.ownerComp.par['Fitnesschop']
        if par is None or not str(par.val).strip():
            return None
        try:
            chop = par.eval()
            return float(chop[0].eval())
        except Exception:
            self.log.warn(f'Fitnesschop {par.val!r} has no channel to read; '
                          f'scoring the image instead.', once=True)
            return None

    def _evolve_judge(self, score: float) -> None:
        evo = self._evo
        if evo['mode'] == 'population':
            self._population_judge(score)
            return
        if evo['best_score'] is None:
            evo['best_score'] = evo['start_score'] = score
        elif score > evo['best_score'] and not self.stats.slow:
            evo['best'], evo['best_score'] = evo['candidate'], score
            evo['kept'] += 1
        evo['history'].append(evo['best_score'])
        print(f'Embryo Evolve {evo["step"]}/{evo["steps"]}: {score:.3f} '
              f'(best {evo["best_score"]:.3f})')
        if evo['stop'] or evo['step'] >= evo['steps']:
            self._evolve_finish()
            return
        evo['step'] += 1
        self._evolve_express(evo['best'].mutate(evo['rate']))

    def _population_judge(self, score: float) -> None:
        """Record one individual's score; build the next one, or the next generation."""
        evo = self._evo
        i = evo['index']
        if self.stats.slow:
            score = -1.0                    # cut by the cook watch: never a parent
        evo['scores'][i] = score
        if evo['best_score'] is None:
            evo['best_score'] = evo['start_score'] = score
        elif score > evo['best_score']:
            evo['best'], evo['best_score'] = evo['candidate'], score
            evo['kept'] += 1
        size = len(evo['pop'])
        print(f'Embryo Evolve gen {evo["step"]}/{evo["steps"]} #{i + 1}/{size}: {score:.3f} '
              f'(best {evo["best_score"]:.3f})')
        if evo['stop']:
            self._evolve_finish()
            return
        pending = [k for k in range(size) if evo['scores'][k] is None]
        if not pending:
            evo['history'].append(evo['best_score'])
            if evo['step'] >= evo['steps']:
                self._evolve_finish()
                return
            evo['step'] += 1
            evo['pop'], evo['scores'] = next_generation(evo['pop'], evo['scores'], evo['rate'])
            pending = [k for k in range(size) if evo['scores'][k] is None]
        evo['index'] = pending[0]
        self._evolve_express(evo['pop'][pending[0]])

    def _evolve_finish(self, aborted: bool = False) -> None:
        evo, self._evo = self._evo, None
        self._still -= evo['still']
        self.log.muted = evo['was_muted']
        if not aborted:
            self.Express(evo['best'])           # still a paused history step
        self._history_paused -= 1
        if self.dna is not None and not evo['start'].same_genes(self.dna):
            self._push_history(evo['start'])
        self.evolve_result = {
            'start': evo['start_score'], 'best': evo['best_score'], 'improved': evo['kept'],
            'generations': evo['step'], 'history': evo['history'], 'dna': evo['best'],
            'aborted': aborted, 'mode': evo['mode'],
            'population': len(evo['pop']) if evo['mode'] == 'population' else 1}
        if evo['start_score'] is not None:
            print(f'Embryo Evolve done: {evo["start_score"]:.3f} -> {evo["best_score"]:.3f} '
                  f'over {evo["step"]} ' + ('generation(s)' if evo['mode'] == 'population' else 'step(s)')
                  + f', {evo["kept"]} kept'
                  + (' (stopped early)' if evo['stop'] or aborted else '') + '.')

    # ------------------------------------------------------------------
    # History (Back)
    # ------------------------------------------------------------------

    def Back(self) -> DNA | None:
        """Re-express the genome before the current one."""
        history = self._read_history()
        if not history:
            self.log.warn('Nothing to go back to.')
            return None
        genome = DNA.from_dict(history.pop())
        self._write_history(history)
        self._history_paused += 1      # going back is not a new step
        try:
            self.Express(genome)
        finally:
            self._history_paused -= 1
        self.log.info(f'Back: {len(history)} earlier genome(s) left.')
        return genome

    @contextmanager
    def _one_history_step(self):
        """Make a batch of builds count as ONE history step (or none)."""
        before = self.Dna
        self._history_paused += 1
        try:
            yield
        finally:
            self._history_paused -= 1
            if (not self._history_paused and before is not None
                    and self.dna is not None and not before.same_genes(self.dna)):
                self._push_history(before)

    def _history_dat(self):
        dat = self.ownerComp.op(config.HISTORY_DAT)
        if dat is None:
            dat = self.ownerComp.create(td.textDAT, config.HISTORY_DAT)
            dat.nodeX = config.LAYOUT_INFRA_X
            dat.nodeY = -5 * config.LAYOUT_ROW_HEIGHT
            dat.nodeWidth, dat.nodeHeight = config.LAYOUT_TILE_W, config.LAYOUT_TILE_H
            dat.comment = 'Earlier genomes, newest last. Pulse Back to step through them.'
        return dat

    def _read_history(self) -> list:
        dat = self.ownerComp.op(config.HISTORY_DAT)
        text = (dat.text if dat is not None else '').strip()
        if not text:
            return []
        try:
            history = json.loads(text)
            return history if isinstance(history, list) else []
        except Exception as exc:
            self.log.error(f'{config.HISTORY_DAT} is unreadable; starting a new history', exc)
            return []

    def _write_history(self, history: list) -> None:
        self._history_dat().text = json.dumps(history[-config.HISTORY_SIZE:])

    def _push_history(self, genome: DNA) -> None:
        self._write_history(self._read_history() + [genome.to_dict()])

    @contextmanager
    def _build_context(self, label: str):
        """Group the whole build into a single undo step.

        DO NOT add ``ownerComp.allowCooking = False`` here.  It looks like the
        obvious optimisation -- every create, connect and parameter write
        propagates a cook, so freezing the COMP for the duration should be a
        clear win.  Measured on TD 2025.33070 it is not: 24/60/120-cell builds
        came out at 0.58x / 1.28x / 1.05x against an unsuspended build, i.e.
        inside the noise.

        And it is actively harmful, for a reason that is not documented
        anywhere: toggling ``allowCooking`` on a COMP RE-INITIALISES that
        COMP's extensions.  The engine instance is replaced mid-build, so
        everything the build recorded on ``self`` -- the genome, the stats --
        is discarded the moment it finishes, silently breaking Mutate,
        Regenerate and SaveDNA.  Verified by marking an instance attribute and
        watching it disappear across the toggle and nothing else.
        """
        undo_open = False
        try:
            td.ui.undo.startBlock(label)
            undo_open = True
        except Exception:
            pass  # No UI (TouchPlayer, or a non-interactive cook).
        try:
            yield
        finally:
            if undo_open:
                try:
                    td.ui.undo.endBlock()
                except Exception:
                    pass

    def _dna_dat(self, create: bool = True):
        """The Text DAT holding the expressed genome."""
        dat = self.ownerComp.op(config.DNA_DAT_NAME)
        if dat is not None or not create:
            return dat
        try:
            dat = self.ownerComp.create(td.textDAT, config.DNA_DAT_NAME)
            # Negative X: generated nodes start at x=0 and march right, so the
            # genome DAT would otherwise be buried under one of them.
            dat.nodeX = config.LAYOUT_INFRA_X
            dat.nodeY = -3 * config.LAYOUT_ROW_HEIGHT
            dat.nodeWidth, dat.nodeHeight = config.LAYOUT_TILE_W, config.LAYOUT_TILE_H
            dat.viewer = True
            dat.activeViewer = False
            dat.comment = 'Expressed genome (JSON). Edit Seed instead of this.'
        except Exception as exc:
            self.log.error('could not create the genome DAT', exc)
            return None
        return dat

    def _store_dna(self, dna: DNA) -> None:
        dat = self._dna_dat()
        if dat is not None:
            dat.text = dna.to_json()

    def _read_stored_dna(self) -> DNA | None:
        dat = self._dna_dat(create=False)
        if dat is None:
            return None
        text = (dat.text or '').strip()
        if not text:
            return None
        try:
            return DNA.from_json(text)
        except Exception as exc:
            self.log.error(f'the genome in {config.DNA_DAT_NAME} is unreadable', exc)
            return None

    def _coerce_dna(self, value) -> DNA:
        if isinstance(value, DNA):
            return value
        if isinstance(value, dict):
            return DNA.from_dict(value)
        if isinstance(value, str):
            stripped = value.lstrip()
            if stripped.startswith('{'):
                return DNA.from_json(value)
            candidate = self._resolve_dat(value)
            if candidate is not None:
                return DNA.from_json(candidate.text)
            return DNA.from_json(Path(value).read_text(encoding='utf-8'))
        candidate = self._resolve_dat(value)
        if candidate is not None:
            return DNA.from_json(candidate.text)
        raise TypeError(f'Cannot read a genome from {value!r}.')

    def _resolve_dat(self, value):
        if value is None:
            return None
        if isinstance(value, str):
            found = self.ownerComp.op(value) or td.op(value)
            return found if (found is not None and found.isDAT) else None
        return value if getattr(value, 'isDAT', False) else None

    def _resolve_path(self, path) -> Path | None:
        """The file a LOAD should read: explicit, else the last one touched."""
        if path is None:
            path = self._par('Dnafile', None)
        return Path(str(path)).expanduser() if path else None

    def _dna_folder(self) -> Path:
        """Where the genome library lives.

        Dnafolder wins.  Failing that, the folder of whatever Dnafile points
        at -- so someone who only ever set the file parameter still gets their
        saves next to it.  Failing that, a `dna` folder beside the project.
        """
        folder = self._par('Dnafolder', None)
        if folder:
            return Path(str(folder)).expanduser()
        current = self._par('Dnafile', None)
        if current:
            return Path(str(current)).expanduser().parent
        try:
            root = Path(td.project.folder)
        except Exception:
            root = Path('.')
        return root / config.DNA_DEFAULT_FOLDER

    def _next_dna_path(self) -> Path:
        """An unused filename in the library folder.

        The genome's own identity goes in the name -- the seed when it has one,
        the operation that produced it when it does not -- so a folder of saves
        can be read without opening any of them.
        """
        folder = self._dna_folder()
        stamp = time.strftime(config.DNA_FILE_STAMP)
        tag = 'nodna'
        # the property, not the attribute: after an extension re-init the
        # cached instance is None until the genome is rehydrated from the DAT
        dna = self.Dna
        if dna is not None:
            if dna.seed is not None:
                tag = f'seed{dna.seed}'
            else:
                tag = str((dna.lineage or {}).get('op') or 'genome')
        base = f'{config.DNA_FILE_PREFIX}_{stamp}_{tag}'
        candidate = folder / f'{base}.json'
        # Two saves inside one second must not silently overwrite each other.
        serial = 2
        while candidate.exists():
            candidate = folder / f'{base}-{serial}.json'
            serial += 1
        return candidate

    def _remember_dna_file(self, path: Path) -> None:
        """Point Dnafile at what was just written, as visible feedback."""
        par = getattr(self.ownerComp.par, 'Dnafile', None)
        if par is None:
            return
        try:
            par.val = str(path)
        except Exception:
            pass
