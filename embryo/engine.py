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
``Pick``             which variant PickVariant keeps
``Debug``            toggle: print progress to the textport
``Dnafile``          default path for :meth:`SaveDNA` / :meth:`LoadDNA`
===================  =========================================================
"""

from __future__ import annotations

import random
import time
from contextlib import contextmanager
from pathlib import Path

import td

from . import config
from .builder import BuildStats, GraphBuilder
from .dna import DNA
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
        self.metrics.par_range = abs(float(
            self._par('Metricrange', config.DEFAULT_METRIC_RANGE)))

        started = time.perf_counter()
        with self._build_context('Embryo Generate'):
            self._resolve_pool(custom_op_pool)
            self.pool.characterise(self.ownerComp)
            self.stats = self.builder.build(dna)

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
                self._bind_modulation()

            # Anything that still cannot cook gets bypassed rather than left
            # red. Runs last, so it judges the finished network.
            self.builder.heal()
            self.builder.relayout()

        self.dna = dna
        self._store_dna(dna)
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
        return self.variants.build(count, self.Dna, rate, node_count)

    def PickVariant(self, index: int | None = None) -> DNA | None:
        """Keep one variant: it becomes the current genome."""
        if index is None:
            index = int(self._par('Pick', 0))
        return self.variants.pick(index)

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
        par = self.ownerComp.par['Seed']
        low, high = 0, 9999
        if par is not None:
            try:
                low, high = int(par.normMin), int(par.normMax)
            except Exception:
                pass
        seed = random.randint(low, max(low, high))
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
        return self.fitness.measure(target)

    def ScoreGenome(self, dna) -> dict:
        """Express a genome and score the result."""
        self.Express(self._coerce_dna(dna))
        return self.Score()

    def RankSeeds(self, seeds, node_count: int | None = None) -> list:
        """Score a range of seeds, best first.

        ``RankSeeds(range(1, 40))`` is the cheapest way to find the handful of
        seeds worth looking at instead of clicking through them.
        """
        if node_count is None:
            node_count = int(self._par('Nodecount', config.DEFAULT_NODE_COUNT))
        was_debug = self.log.enabled
        self.log.enabled = False
        results = []
        try:
            for seed in seeds:
                self.GenerateNetwork(seed, node_count)
                metrics = self.Score()
                results.append((seed, metrics['score'], metrics))
        finally:
            self.log.enabled = was_debug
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

    def Evolve(self, generations: int | None = None, rate: float | None = None,
               express_best: bool = True) -> dict:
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

        was_debug = self.log.enabled
        self.log.enabled = False

        # Freeze the animation for the duration. Measured with Chopdrive at
        # 0.35, the same network scores anywhere in 0.4330..0.4683 depending on
        # where the CHOP happens to be that frame -- a spread of 0.035. Compare
        # two genomes across that and the phase of the animation decides the
        # winner as often as the genome does.
        drive_par = self.ownerComp.par['Chopdrive']
        previous_drive = drive_par.eval() if drive_par is not None else None
        if drive_par is not None:
            drive_par.val = 0.0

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
                if score > best_score:
                    best, best_score = candidate, score
                    improved += 1
                history.append(best_score)
        finally:
            if drive_par is not None and previous_drive is not None:
                drive_par.val = previous_drive
            self.log.enabled = was_debug

        # Re-express AFTER restoring the drive, so what you are left looking at
        # animates the way it will from now on.
        if express_best:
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
            if resolved is None or not resolved.exists():
                raise FileNotFoundError(f'No genome file at {resolved}.')
            dna = DNA.from_json(resolved.read_text(encoding='utf-8'))

        self.log.info(f'Loaded {dna!r}.')
        return self.Express(dna) if express else dna

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _bind_modulation(self) -> None:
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
        fraction = min(1.0, max(0.0, float(
            self._par('Chopdrive', config.DEFAULT_CHOP_DRIVE))))

        # Everything the drive is built from is off limits: binding one of
        # those parameters back to the drive is a cook dependency loop.
        upstream: set = set()
        stack = [drive]
        while stack and len(upstream) < 2000:
            node = stack.pop()
            try:
                sources = node.inputs
            except Exception:
                continue
            for source in sources:
                if source.id not in upstream:
                    upstream.add(source.id)
                    stack.append(source)

        max_nodes = max(0, int(self._par('Maxanimated', config.DEFAULT_MAX_ANIMATED)))
        self.metrics.bind_modulation(config.DRIVE_CHOP, channels, fraction,
                                     upstream, max_nodes)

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
        if not path:
            return self._next_dna_path()
        return Path(str(path)).expanduser()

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
