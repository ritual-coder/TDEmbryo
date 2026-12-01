"""Expression: turning a genome into an actual TouchDesigner network.

The build runs in five passes, each of which leaves the graph in a valid state:

1. :meth:`GraphBuilder.create_cells`  -- function genes select operator types.
2. :meth:`GraphBuilder.connect`       -- topology genes select wires.
3. :meth:`GraphBuilder.repair`        -- starved inputs get a generator.
4. :meth:`GraphBuilder.converge`      -- loose ends funnel into one null per family.
5. :meth:`GraphBuilder.wire_targets`  -- name-reference parameters get filled in.

Two invariants hold throughout.  Every operator this class creates is tagged,
so :meth:`clear` can always find it again regardless of naming.  And wires only
ever run from a lower cell index to a higher one, which makes the graph acyclic
by construction rather than by inspection.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field

import td

from . import config
from .dna import DNA, derive, derive_unit
from .genepool import GenePool, OpSpec
from .log import Log
from .output import OutputStage


def _out(op):
    """What to wire FROM: a COMP gene connects through its output connector."""
    return op.outputConnectors[0] if getattr(op, 'isCOMP', False) else op


@dataclass
class Cell:
    """One expressed gene: the operator plus the genes that produced it."""

    index: int
    op: object
    spec: OpSpec | None
    function_gene: int = 0
    topology_gene: int = 0
    metric_gene: float = 0.5
    role: str = 'body'          # body | repair | converge | drive | render | output
    mutable: bool = True        # may AssignMetrics touch this node's parameters?

    #: Explicit placement for output-stage nodes, whose ordering comes from the
    #: pipeline rather than from wires (a geometryCOMP has no inputs at all,
    #: so depth alone would park it in the first column).
    layout_column: int | None = None
    layout_row: int = 0

    #: False once the node is known not to feed the selected output. In CGP
    #: terms this is a neutral gene: it carries information, contributes
    #: nothing right now, and a mutation can bring it back.
    active: bool = True

    #: Parameters copied from the user's own pool operator (their clip, text,
    #: colour...). Metric genes never touch these: hand-set means intended.
    locked: frozenset = frozenset()

    @property
    def family(self) -> str:
        # A COMP gene counts as the family of its out operator (TOP, CHOP...).
        if self.spec is not None and self.spec.op_type.startswith(config.COMP_GENE_PREFIX):
            return self.spec.family
        try:
            return self.op.family
        except Exception:
            return ''

    @property
    def alive(self) -> bool:
        try:
            return bool(self.op) and self.op.valid
        except Exception:
            return False


@dataclass
class BuildStats:
    """What the last build actually did.  Returned so callers can log or
    evaluate fitness without re-walking the network."""

    created: int = 0
    failed: int = 0
    wires: int = 0
    repaired: int = 0
    converged: int = 0
    targets: int = 0
    cleared: int = 0
    pruned: int = 0
    healed: int = 0
    slow: int = 0
    families: dict = field(default_factory=dict)

    def summary(self) -> str:
        fam = ' '.join(f'{k}:{v}' for k, v in sorted(self.families.items()))
        return (
            f'{self.created} nodes, {self.wires} wires, {self.repaired} repairs, '
            f'{self.converged} converge nodes, {self.targets} par targets'
            + (f' [{fam}]' if fam else '')
            + (f', {self.pruned} neutral' if self.pruned else '')
            + (f', {self.healed} bypassed' if self.healed else '')
            + (f', {self.slow} over the cook budget' if self.slow else '')
            + (f' ({self.failed} failed)' if self.failed else '')
        )


class GraphBuilder:
    """Builds and clears the phenotype inside one owner COMP."""

    def __init__(self, owner_comp, pool: GenePool, log: Log,
                 optional_input_chance: float = config.DEFAULT_OPTIONAL_INPUT_CHANCE,
                 levels_back: int = config.DEFAULT_LEVELS_BACK,
                 output_mode: str = config.DEFAULT_OUTPUT_MODE,
                 remove_dead: bool = config.DEFAULT_REMOVE_DEAD):
        self.owner = owner_comp
        self.pool = pool
        self.log = log
        self.optional_input_chance = optional_input_chance
        self.levels_back = levels_back
        self.output_mode = output_mode
        self.remove_dead = remove_dead
        self.family_mode = config.DEFAULT_FAMILY_MODE
        #: Off when Chopdrive is 0: no geometry spin, no forced timeslice, and
        #: stock time expressions (noiseSOP's tz = absTime.seconds) frozen.
        self.animate = True
        #: The user's own CHOP merged into the drive (Drivechop), or None.
        self.drive_source = None
        #: (width, height) of embryoOut and everything pinned to it (Outputres).
        self.output_resolution = config.OUTPUT_RESOLUTION
        #: Probability a mutated bridge gene is on (Bridgechance).
        self.bridge_chance = config.DEFAULT_BRIDGE_CHANCE
        #: Per-cell type names to resolve against a changed pool (or None),
        #: and the types the last build actually used, per cell.
        self.resolve_types = None
        self.built_types: list = []
        #: True once the genome's modulation-style switch is on (set per build).
        self.styled = False
        #: Your own operators outside the COMP (Sources), offered as inputs.
        self.sources: list = []
        #: How many Knob parameters feed the drive (0 = none).
        self.knob_count = 0
        #: The genome-input cells made from :attr:`sources` this build.
        self.inputs: list[Cell] = []
        self.cells: list[Cell] = []
        self.stats = BuildStats()
        #: family -> chain-end operator, produced by :meth:`converge`.
        self.stages: dict = {}

    def track(self, node, role: str = 'body', mutable: bool = True) -> Cell:
        """Register an operator so it is cleared, laid out and counted."""
        cell = Cell(index=len(self.cells), op=node, spec=self.pool.spec_for(node),
                    role=role, mutable=mutable)
        self.cells.append(cell)
        return cell

    # ------------------------------------------------------------------
    # Teardown
    # ------------------------------------------------------------------

    def clear(self) -> int:
        """Destroy everything Embryo has ever created in this COMP.

        Tag-based first, then a name sweep for anything created by v1 of the
        engine (whose converge and output nodes were never cleaned up) or by a
        probe that died before it could be destroyed.
        """
        victims = {}

        def collect(found):
            for child in found or ():
                try:
                    if child is not None and child.valid:
                        victims[child.id] = child
                except Exception:
                    continue

        try:
            collect(self.owner.findChildren(tags=[config.EMBRYO_TAG], depth=1))
        except Exception as exc:
            self.log.error('tag-based clear failed; falling back to name matching', exc)

        for pattern in config.LEGACY_NAME_GLOBS:
            try:
                collect(self.owner.findChildren(name=pattern, depth=1))
            except Exception:
                continue

        destroyed = 0
        for child in victims.values():
            # Destroying an operator takes its docked companions with it, so a
            # victim collected a moment ago may already be gone by the time we
            # reach it.  That is the cascade working, not a failure -- only a
            # destroy that raises on a still-valid op is worth reporting.
            try:
                if not child.valid:
                    continue
            except Exception:
                continue
            try:
                child.destroy()
                destroyed += 1
            except Exception as exc:
                try:
                    still_there = child.valid
                except Exception:
                    still_there = False
                if still_there:
                    self.log.error(f'could not destroy {child}', exc)

        self.cells = []
        if destroyed:
            self.log.info(f'Cleared {destroyed} generated node(s).')
        return destroyed

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, dna: DNA) -> BuildStats:
        self.stats = BuildStats()
        self.stats.cleared = self.clear()
        self.create_sources()
        self.create_cells(dna)
        self.connect()
        self.repair()
        self.stages = self.converge(dna)
        self.wire_targets()
        # NOTE: finalize() and relayout() are deliberately NOT called here.
        # The output stage measures the geometry to frame the camera, and the
        # geometry is not final until metric genes have been applied -- a
        # randomised transformSOP can rescale it by an order of magnitude. The
        # engine calls them after AssignMetrics. See EmbryoEngine.Express.
        for cell in self.cells:
            family = cell.family or '?'
            self.stats.families[family] = self.stats.families.get(family, 0) + 1
        return self.stats

    # -- pass 0 ---------------------------------------------------------

    def create_sources(self) -> None:
        """Your own operators (Sources) as genome inputs, like CGP's program inputs.

        Each is pulled in by a select operator -- a wire cannot cross the COMP
        boundary -- and is always within reach of the cells of its family,
        whatever Levelsback says. Indexes are negative so they never collide
        with a genome cell. None set, nothing created: seeds build as before.
        """
        self.inputs = []
        for n, source in enumerate(self.sources):
            op_type, par_name = config.SOURCE_SELECT[source.family]
            node = self._create(op_type, f'{config.SOURCE_PREFIX}_{n}')
            if node is None:
                continue
            try:
                setattr(node.par, par_name, node.relativePath(source))
            except Exception as exc:
                self.log.error(f'could not read Source {source.path}', exc)
            self._place(node, n)
            cell = Cell(index=-1 - n, op=node, spec=self.pool.spec_for(node),
                        role='input', mutable=False)
            self.cells.append(cell)
            self.inputs.append(cell)
        if self.inputs:
            self.log.info(f'Sources: {", ".join(s.path for s in self.sources)}.')

    # -- pass 1 ---------------------------------------------------------

    def create_cells(self, dna: DNA) -> None:
        """Function genes -> operators.

        Every *distinct* type in the pool is guaranteed a slot in a
        DNA-shuffled prefix, so no gene of the vocabulary goes unexpressed.
        Remaining slots sample the pool with duplicates intact, which is how a
        user weights the pool by dropping three Noise TOPs into the GenePool.
        """
        usable = self.pool.usable_types
        exemplars = self.pool.usable_exemplars
        self.built_types = []
        by_name: dict = {}
        for position, name in enumerate(usable):
            by_name.setdefault(name, []).append(position)
        resolved, missing = 0, []
        if not usable:
            self.log.warn('Gene pool is empty after characterisation; nothing to build.')
            return
        if not len(dna):
            self.log.warn('Genome has zero cells; nothing to build.')
            return

        distinct = list(dict.fromkeys(usable))
        if len(dna) < len(distinct):
            # The forced prefix gives each distinct type one slot. With fewer
            # cells than types, the remainder simply never appear -- the pool
            # looks bigger than the genome can express.
            self.log.warn(
                f'Nodecount is {len(dna)} but the pool has {len(distinct)} distinct types, '
                f'so {len(distinct) - len(dna)} of them cannot appear. '
                f'Raise Nodecount to at least {len(distinct)} to use the whole vocabulary.')
        order_gene = dna.function_genes[0]
        forced = sorted(distinct, key=lambda t: derive(order_gene, 'order', t))
        if len(dna) < len(forced):
            forced = self._family_first(forced)

        for i, gene in enumerate(dna.function_genes):
            wanted = (self.resolve_types[i] if self.resolve_types
                      and i < len(self.resolve_types) else None)
            if wanted in by_name:
                # Built as this type before: keep it, even if the pool moved it.
                positions = by_name[wanted]
                op_type = wanted
                exemplar = exemplars[positions[gene % len(positions)]]
                resolved += 1
            elif i < len(forced):
                if wanted:
                    missing.append(wanted)
                op_type = forced[i]
                exemplar = self.pool.exemplar_for(op_type)
            else:
                if wanted:
                    missing.append(wanted)
                op_type = usable[gene % len(usable)]
                # The same index picks the exemplar, so two moviefileinTOPs
                # with different clips stay two different genes.
                exemplar = exemplars[gene % len(usable)]
            self.built_types.append(op_type)
            node = self._create(op_type, f'{config.NODE_PREFIX}_{i}')
            if node is None:
                self.stats.failed += 1
                continue
            self._place(node, i)
            self.cells.append(Cell(
                index=i,
                op=node,
                spec=self.pool.specs.get(op_type) or self.pool.spec_for(node),
                function_gene=gene,
                topology_gene=dna.topology_genes[i],
                metric_gene=dna.metric_genes[i],
                locked=self._adopt(node, exemplar),
            ))
            self.stats.created += 1

        if self.resolve_types:
            self.log.warn(f'Pool changed: {resolved} of {len(dna)} cell(s) kept their operator '
                          f'type by name' + (f'; not in the pool any more: '
                          f'{", ".join(sorted(set(missing)))}' if missing else '') + '.')
        self.log.info(f'Created {self.stats.created} node(s) from {len(dna)} gene(s).')

    def _family_first(self, types: list[str]) -> list[str]:
        """Reorder so the first entry of every family comes first.

        The forced prefix hands each distinct type a slot, but a genome shorter
        than the vocabulary only reaches the first ``len(dna)`` of them -- and
        whichever types fall past the end simply never appear. With one CHOP in
        a ten-type pool and Nodecount 8 that is a two-in-ten chance per build of
        a network with NO CHOP at all: no drive, nothing animated, and the CHOP
        branch looks broken when it is merely absent.

        Putting one type per family at the front means a truncated prefix still
        covers every family the pool offers. Order within the front group, and
        of everything after it, stays genome-derived.
        """
        first, rest, seen = [], [], set()
        for op_type in types:
            spec = self.pool.specs.get(op_type)
            family = spec.family if spec is not None else None
            if family is not None and family not in seen:
                seen.add(family)
                first.append(op_type)
            else:
                rest.append(op_type)
        return first + rest

    # -- pass 2 ---------------------------------------------------------

    def connect(self) -> None:
        """Topology genes -> wires.

        Sources are drawn from a per-family bucket of *already placed* cells,
        so a wire can only ever point backwards and the graph cannot contain a
        cycle.  The draw indexes into that bucket directly, which is what makes
        the choice genuinely seed-driven -- v1 picked a global index and then
        scanned outwards for the nearest family match, which meant "nearest"
        won almost every time and the topology barely varied with the seed.
        """
        buckets: dict[str, list[Cell]] = {}

        for cell in self.cells:
            if cell.role == 'input':
                continue
            pool_for_family = buckets.setdefault(cell.family, [])

            wanted = self._desired_input_count(
                cell, bool(pool_for_family) or any(s.family == cell.family for s in self.inputs))
            if wanted:
                self._wire_cell(cell, pool_for_family, wanted)

            pool_for_family.append(cell)

        self.log.info(f'Wired {self.stats.wires} connection(s).')

    def _desired_input_count(self, cell: Cell, has_candidates: bool) -> int:
        spec = cell.spec
        if spec is None or not spec.accepts_inputs:
            return 0
        try:
            if not len(cell.op.inputConnectors):
                return 0
        except Exception:
            return 0
        if not has_candidates:
            return 0

        wanted = spec.required_inputs
        if wanted == 0:
            # Optional wiring.  Many TouchDesigner filters report minInputs of
            # 0 because they will happily pass black through.  v1 treated all
            # of them as pure sources and never wired them, which is why its
            # graphs came out wide and shallow instead of deep.
            if derive_unit(cell.topology_gene, 'optional') < self.optional_input_chance:
                wanted = 1

        if spec.max_inputs > 0:
            wanted = min(wanted, spec.max_inputs)
        return wanted

    def _wire_cell(self, cell: Cell, candidates: list[Cell], wanted: int) -> None:
        used: set[int] = set()
        for slot in range(wanted):
            source = self._draw_source(cell, candidates, slot, used)
            if source is None:
                break
            connector = self._free_input_connector(cell.op)
            if connector is None:
                break
            try:
                connector.connect(_out(source.op))
                used.add(source.index)
                self.stats.wires += 1
            except Exception as exc:
                self.log.error(f'{source.op.name} -> {cell.op.name} (input {slot})', exc)

    def _draw_source(self, cell: Cell, candidates: list[Cell], slot: int,
                     used: set[int]) -> Cell | None:
        """Pick a source, avoiding feeding the same node into two inputs of a
        combiner (a Composite of X over X is a wasted node).

        The draw is restricted to the last :attr:`levels_back` cells of the
        family -- CGP's levels-back parameter.  Drawing from every earlier cell
        instead looks fair and is not: a cell can only be chosen by cells that
        come after it, so the first cell is a candidate for the whole genome and
        the last is a candidate for nobody.  Measured, that left the final third
        of the genome feeding nothing in every single run, and capped graph
        depth at about five because any chain could jump straight back to cell
        zero.  The window equalises participation and deepens the graph.
        """
        window = candidates
        if self.levels_back and self.levels_back > 0:
            window = candidates[-self.levels_back:]
        # Sources are always reachable, like CGP program inputs.
        window = [s for s in self.inputs if s.family == cell.family] + window
        if not window:
            return None

        attempts = min(len(window), 8)
        for retry in range(attempts):
            pick = window[derive(cell.topology_gene, 'input', slot, retry) % len(window)]
            if pick.index not in used and pick.alive:
                return pick
        # Every candidate is already feeding this node. Return nothing rather
        # than wiring the same source into two inputs: a displace of X by X, or
        # a difference of X and X, is a guaranteed flat result. Leaving the slot
        # empty hands it to repair(), which injects a fresh generator instead --
        # strictly more useful than a self-referential input.
        return None

    # -- pass 3 ---------------------------------------------------------

    def repair(self) -> None:
        """Feed any operator still short of its required inputs.

        Without this, a Blur TOP that the topology never reached sits in the
        network showing an error.  Repair generators come from the user's own
        pool where possible, so the repair still looks like their vocabulary.
        """
        for cell in list(self.cells):
            spec = cell.spec
            if spec is None or not cell.alive:
                continue
            try:
                missing = spec.required_inputs - len(cell.op.inputs)
            except Exception:
                continue
            if missing <= 0:
                continue

            gen_type = self.pool.pick_generator(
                cell.family, derive(cell.topology_gene, 'repair'))
            if not gen_type:
                self.log.warn(
                    f'{cell.op.name} needs {missing} more input(s) but no {cell.family} '
                    f'generator is available.', once=True)
                continue

            for k in range(missing):
                node = self._create(gen_type, f'{config.GEN_PREFIX}_{cell.index}_{k}')
                if node is None:
                    self.stats.failed += 1
                    continue
                try:
                    node.nodeX = cell.op.nodeX - config.LAYOUT_COL_WIDTH
                    node.nodeY = cell.op.nodeY + 120 + (90 * k)
                except Exception:
                    pass

                connector = self._free_input_connector(cell.op)
                if connector is not None:
                    try:
                        connector.connect(_out(node))
                        self.stats.wires += 1
                    except Exception as exc:
                        self.log.error(f'repair wire into {cell.op.name}', exc)

                self.cells.append(Cell(
                    index=len(self.cells),
                    op=node,
                    spec=self.pool.spec_for(node),
                    function_gene=derive(cell.function_gene, 'repair', k),
                    topology_gene=derive(cell.topology_gene, 'repair', k),
                    metric_gene=derive_unit(cell.metric_gene, 'repair', k),
                    role='repair',
                    locked=self._adopt(node, self.pool.exemplar_for(gen_type)),
                ))
                self.stats.repaired += 1

        if self.stats.repaired:
            self.log.info(f'Injected {self.stats.repaired} generator(s) to repair starved inputs.')

    # -- pass 4 ---------------------------------------------------------

    def converge(self, dna: DNA | None = None) -> dict:
        """Funnel every loose end of a family into a single ``embryoStage_*`` null.

        Returns ``family -> chain-end operator``.  These are intermediate, not
        results: :class:`~embryo.output.OutputStage` turns them into one image.
        """
        stages: dict[str, object] = {}
        select = self.output_mode == config.OUTPUT_MODE_SELECT

        for index, family in enumerate(config.CONVERGE_FAMILIES):
            if select:
                final = self._select_output(family, dna, index)
                if final is None:
                    continue
                loose = []
            else:
                # An unused Source is not a loose end: your webcam should not
                # appear in the picture unless the genome wired it in.
                loose = [c for c in self.cells
                         if c.family == family and c.alive and c.role != 'input'
                         and self._is_loose(c.op)]
                if not loose:
                    continue
                draw = derive(loose[0].topology_gene, 'converge', family)
                final = self._chain_combine(loose, family, draw)
                if final is None:
                    continue

            null_type = config.NULL_TYPES.get(family)
            if not null_type:
                continue
            null_op = self._create(null_type, f'{config.STAGE_PREFIX}_{family}')
            if null_op is None:
                continue
            try:
                null_op.nodeX = final.nodeX + config.LAYOUT_COL_WIDTH
                null_op.nodeY = final.nodeY
                final.outputConnectors[0].connect(null_op)
                self.stats.wires += 1
            except Exception as exc:
                self.log.error(f'could not terminate the {family} chain', exc)
            self.cells.append(Cell(
                index=len(self.cells), op=null_op, spec=self.pool.spec_for(null_op),
                role='converge', mutable=False))   # a null has nothing worth tuning
            self.stats.converged += 1
            stages[family] = null_op
            if select:
                self.log.info(f'{family}: output gene selected {final.name} -> {null_op.name}')
            else:
                self.log.info(f'{family}: {len(loose)} loose end(s) -> {null_op.name}')
        return stages

    def _select_output(self, family: str, dna: DNA | None, index: int):
        """Let the output gene choose one node of ``family`` as the result.

        The choice is restricted to the DEEPER half of the family, ranked by
        how much graph actually sits behind each node. An unrestricted gene is
        free to pick a bare generator, which is valid CGP and visually useless:
        measured, selecting by list position gave a flat output on 3 seeds in
        16, against 0 for converge mode. Position in the cell list is a poor
        proxy for depth, because a late cell can still be fed directly by a
        repair generator.

        Half the field is still a real choice -- this biases the gene, it does
        not decide for it.
        """
        candidates = [c for c in self.cells
                      if c.family == family and c.alive and c.role == 'body']
        if not candidates:
            return None

        depths = self._body_depths()
        ranked = sorted(candidates, key=lambda c: (depths.get(c.op.id, 0), c.index))
        deep = ranked[len(ranked) // 2:] or ranked

        gene = dna.output_gene(index) if dna is not None else 0
        start = gene % len(deep)

        # Walk from the gene's pick past any candidate that is provably blank.
        threshold = config.OUTPUT_VIABILITY_MIN
        if threshold > 0 and family == 'TOP':
            for step in range(len(deep)):
                candidate = deep[(start + step) % len(deep)]
                if self._has_variation(candidate.op, threshold):
                    if step:
                        self.log.info(
                            f'{family}: output gene picked {deep[start].op.name} '
                            f'(blank); took {candidate.op.name} instead.')
                    return candidate.op
            self.log.warn(f'Every {family} output candidate is blank; '
                          f'using the gene\'s pick.')
        return deep[start].op

    @staticmethod
    def _has_variation(node, threshold: float) -> bool:
        """Does this TOP carry any visible variation?

        Sampled on a coarse grid rather than measured with an analyzeTOP: a
        uniform image is uniform at every point, so the grid detects the case
        we care about exactly, and it needs no extra operators to create,
        connect and clean up mid-build.
        """
        try:
            width, height = int(node.width), int(node.height)
            if width < 2 or height < 2:
                return True
            n = max(2, config.OUTPUT_VIABILITY_GRID)
            lo = hi = None
            for i in range(n):
                for j in range(n):
                    x = min(width - 1, (width * (2 * i + 1)) // (2 * n))
                    y = min(height - 1, (height * (2 * j + 1)) // (2 * n))
                    px = node.sample(x=x, y=y)
                    lum = (px[0] + px[1] + px[2]) / 3.0
                    lo = lum if lo is None else min(lo, lum)
                    hi = lum if hi is None else max(hi, lum)
                    if hi - lo >= threshold:
                        return True
            return False
        except Exception:
            return True     # cannot tell -- do not reject it

    def _body_depths(self) -> dict:
        """How much graph sits behind each cell, counted in wires."""
        depth: dict = {}
        for cell in self.cells:
            if not cell.alive:
                continue
            self._depth_of(cell.op, depth, 0)
        return depth

    def _depth_of(self, node, depth: dict, guard: int) -> int:
        if node.id in depth:
            return depth[node.id]
        if guard > 200:
            return 0
        depth[node.id] = 0           # guards against a parameter-induced cycle
        best = 0
        try:
            sources = node.inputs
        except Exception:
            sources = []
        for source in sources:
            best = max(best, self._depth_of(source, depth, guard + 1) + 1)
        depth[node.id] = best
        return best

    def mark_active(self, stages: dict) -> None:
        """Flag every cell that actually feeds one of the chain ends.

        Anything else is a neutral gene. Both wires AND name-reference
        parameters count as feeding, so a node pulled in by a Select TOP is
        active even though nothing is wired to it.
        """
        producers: dict[int, set] = {}
        by_id = {}
        for cell in self.cells:
            if not cell.alive:
                continue
            by_id[cell.op.id] = cell
            sources = set()
            try:
                for source in cell.op.inputs:
                    sources.add(source.id)
            except Exception:
                pass
            try:
                for par_name in config.TARGET_PARAMS:
                    par = cell.op.par[par_name]
                    if par is None:
                        continue
                    target = self.owner.op(str(par.val).strip())
                    if target is not None:
                        sources.add(target.id)
            except Exception:
                pass
            producers[cell.op.id] = sources

        reached: set = set()
        stack = [op.id for op in stages.values() if op is not None]
        reached.update(stack)
        while stack:
            for source in producers.get(stack.pop(), ()):
                if source not in reached:
                    reached.add(source)
                    stack.append(source)

        for cell in self.cells:
            if cell.role != 'body' and cell.role != 'repair':
                continue
            # MATs are never wired -- finalize() assigns one later -- so they
            # must not be pruned as neutral before they can be chosen.
            cell.active = ((not cell.alive) or (cell.op.id in reached)
                           or cell.family == 'MAT')

    def prune(self) -> int:
        """Switch off, or delete, the neutral genes.

        Kept by default rather than deleted: an inactive node is a gene the
        next mutation can reach, and seeing it is the point. It is bypassed and
        dimmed so it costs nothing and reads as switched off.
        """
        dead = [c for c in self.cells if c.alive and not c.active]
        if not dead:
            return 0

        if self.remove_dead:
            for cell in dead:
                try:
                    cell.op.destroy()
                except Exception as exc:
                    self.log.error(f'could not remove neutral gene {cell.op.name}', exc)
            self.cells = [c for c in self.cells if c.alive]
            self.log.info(f'Removed {len(dead)} neutral gene(s).')
            return len(dead)

        for cell in dead:
            try:
                cell.op.bypass = True
                cell.op.viewer = False
                cell.op.color = config.INACTIVE_COLOR
            except Exception:
                continue
        self.log.info(f'{len(dead)} neutral gene(s) left inert '
                      f'({len(self.cells) - len(dead)} active).')
        return len(dead)

    def _chain_combine(self, cells: list[Cell], family: str, draw: int):
        """Reduce many loose ends to one operator, chaining combiners in tiers.

        v1 plugged N loose ends into a single combiner and silently lost every
        source past the combiner's input limit.  Here a 2-input combiner and 9
        loose ends produces a balanced tree instead of dropping 7 of them.
        """
        current = [c.op for c in cells if c.alive]
        if not current:
            return None
        if len(current) == 1:
            return current[0]

        combiner_type = self.pool.pick_combiner(family, draw)
        if not combiner_type:
            self.log.warn(f'Cannot converge {family}: no combiner available.', once=True)
            return current[0]

        spec = self.pool.specs.get(combiner_type)
        capacity = spec.max_inputs if (spec and spec.max_inputs > 0) else len(current)
        capacity = max(2, capacity)

        base_x = max(self._node_x(op) for op in current)
        tier = 0
        while len(current) > 1:
            next_tier = []
            for group_no, start in enumerate(range(0, len(current), capacity)):
                group = current[start:start + capacity]
                if len(group) == 1:
                    next_tier.append(group[0])
                    continue
                combiner = self._create(
                    combiner_type, f'{config.CONVERGE_PREFIX}_{family}_{tier}_{group_no}')
                if combiner is None:
                    next_tier.extend(group)
                    continue
                try:
                    combiner.nodeX = base_x + config.LAYOUT_COL_WIDTH * (tier + 1)
                    combiner.nodeY = sum(self._node_y(op) for op in group) / len(group)
                except Exception:
                    pass
                for source in group:
                    connector = self._free_input_connector(combiner)
                    if connector is None:
                        break
                    try:
                        connector.connect(_out(source))
                        self.stats.wires += 1
                    except Exception as exc:
                        self.log.error(f'converge wire {source.name} -> {combiner.name}', exc)
                # Combiners in the converge tree ARE part of the organism: their
                # blend amounts are as expressive as any other node's, and the
                # original engine tuned them too. Only the delivery path after
                # them (fit / transform / out / camera) is held neutral, so the
                # frame around the result stays predictable.
                self.cells.append(Cell(
                    index=len(self.cells), op=combiner,
                    spec=self.pool.spec_for(combiner), role='converge', mutable=True,
                    locked=self._adopt(combiner, self.pool.exemplar_for(combiner_type)),
                    # Styled genomes give each merge node its own gene; the
                    # 0.5 default made every merge tune and animate the SAME
                    # parameters in every build (crossTOP tx/ty, 37 of 20).
                    metric_gene=(derive_unit(draw, 'merge', family, tier, group_no)
                                 if self.styled else 0.5)))
                self.stats.converged += 1
                next_tier.append(combiner)

            if len(next_tier) >= len(current):
                # No progress (every group failed to build) -- stop rather than spin.
                self.log.warn(f'Converge stalled for {family} at {len(current)} node(s).')
                return next_tier[0]
            current = next_tier
            tier += 1

        return current[0]

    # -- pass 5 ---------------------------------------------------------

    def wire_targets(self) -> None:
        """Fill in parameters that reference an operator by name rather than
        by wire (Select TOP's ``top``, Feedback TOP's ``top``, and friends)."""
        positions: dict[str, list[int]] = {}
        members: dict[str, list[Cell]] = {}
        for pos, cell in enumerate(self.cells):
            positions.setdefault(cell.family, []).append(pos)
            members.setdefault(cell.family, []).append(cell)

        # Who reads whom. Wires are only half of it: a name-reference parameter
        # is a real data dependency too, so two of them can close a loop between
        # themselves without a single backwards wire. Observed as a cook
        # dependency loop 5 -> 22 -> 20 -> 21 -> 15 -> 10 -> 5 where every
        # backwards step was a `top` parameter. The index is updated as targets
        # are assigned, so each new target is checked against the ones already
        # placed in this same pass.
        dependents: dict[int, set] = {}
        for cell in self.cells:
            if not cell.alive:
                continue
            try:
                sources = cell.op.inputs
            except Exception:
                continue
            for source in sources:
                dependents.setdefault(source.id, set()).add(cell.op.id)

        for pos, cell in enumerate(self.cells):
            if not cell.alive or cell.role == 'input':   # a Source already points at yours
                continue
            op_type = getattr(cell.op, 'OPType', type(cell.op).__name__)
            try:
                par_owner = cell.op.par
                companions = {d.name for d in cell.op.docked}
            except Exception:
                continue

            for par_name, expected_family in config.TARGET_PARAMS.items():
                par = getattr(par_owner, par_name, None)
                if par is None:
                    continue

                if op_type in config.FEEDBACK_TYPES and par_name in ('top', 'targettop'):
                    self._wire_feedback(cell, par)
                    continue

                # Skip only the targets TouchDesigner wired to this operator's
                # OWN docked companion -- a fresh rampTOP points .dat at its
                # <name>_keys table, and repointing that breaks the ramp.
                # Anything else is fair game: re-targeting is the whole point
                # of this pass, and refusing every non-empty parameter (an
                # earlier, blunter version of this guard) quietly disabled it.
                try:
                    current = str(par.val).strip()
                except Exception:
                    continue
                if current and current in companions:
                    continue

                target = self._pick_target(
                    cell, pos, expected_family, par_name, positions, members, dependents)
                if target is None:
                    continue
                try:
                    par.val = target.op.name
                    dependents.setdefault(target.op.id, set()).add(cell.op.id)
                    self.stats.targets += 1
                except Exception as exc:
                    self.log.error(f'{cell.op.name}.{par_name} = {target.op.name}', exc)

        if self.stats.targets:
            self.log.info(f'Filled {self.stats.targets} parameter target(s).')

    def _wire_feedback(self, cell: Cell, par) -> None:
        """A Feedback TOP has to point at a node it physically feeds, or the
        loop never closes.  Everything downstream of it is a valid choice; the
        node it is directly plugged into is the useful one."""
        try:
            downstream = cell.op.outputs
        except Exception:
            return
        if not downstream:
            return
        try:
            par.val = downstream[0].name
            self.stats.targets += 1
        except Exception as exc:
            self.log.error(f'feedback target on {cell.op.name}', exc)

    def _pick_target(self, cell: Cell, pos: int, family: str, par_name: str,
                     positions: dict, members: dict, dependents: dict) -> Cell | None:
        """Pick a node for a name-reference parameter, downstream first.

        Reaching FORWARD is the interesting direction and is what the original
        engine did: a Select TOP that pulls from further along the graph folds
        a later part of the network back into an earlier one, which is where
        the surprising structures come from.

        The catch is that it can also build a cook dependency loop -- if the
        node it points at is itself fed by this one, each depends on the other
        and TouchDesigner reds out the whole branch.  So forward candidates are
        filtered by reachability: any node this cell can actually reach through
        wires is excluded, and only genuinely independent forward nodes are
        eligible.  Failing that it falls back to upstream, which can never loop
        because wires only run from lower cell index to higher.

        Feedback nodes need the loop and are handled in :meth:`_wire_feedback`
        before this method is reached.

        The split point comes from bisection over the family's position list
        rather than rebuilding a filtered list per node per parameter, which is
        what made the original targeting pass quadratic.
        """
        family_positions = positions.get(family)
        if not family_positions:
            return None
        family_members = members[family]
        split = bisect_right(family_positions, pos)
        draw = derive(cell.topology_gene, 'target', par_name)

        # Reachability is checked on BOTH directions, not just forward.
        # "Earlier in the cell list" is only a safe proxy for "upstream" among
        # body cells, where wires run low index to high. A repair generator is
        # appended late but FEEDS an early node, so by index almost everything
        # looks upstream of it while in data-flow terms much of it is
        # downstream. Trusting the index there produced a real loop:
        #   gen -> node_0 (wire), node_0 -> node_4 (wire), node_4 -> gen (par).
        reachable = self._descendants(cell.op, dependents)

        forward = [c for c in family_members[split:]
                   if c.alive and c.op is not cell.op and c.op.id not in reachable]
        if forward:
            return forward[draw % len(forward)]

        upstream = [c for c in family_members[:split]
                    if c.alive and c.op is not cell.op and c.op.id not in reachable]
        if upstream:
            return upstream[draw % len(upstream)]
        return None

    @staticmethod
    def _descendants(start, dependents: dict, limit: int = 2000) -> set:
        """Every operator that depends on ``start``, directly or transitively.

        Walks the combined dependency index -- wires AND name-reference
        parameters. Following wires alone is not enough: a chain of `top`
        parameters can lead back to the starting operator without any backwards
        wire, and pointing a new target into that chain closes a cook loop.
        """
        seen: set = set()
        stack = [start.id]
        while stack and len(seen) < limit:
            for follower in dependents.get(stack.pop(), ()):  # type: ignore[arg-type]
                if follower not in seen:
                    seen.add(follower)
                    stack.append(follower)
        return seen

    # -- pass 6 ---------------------------------------------------------

    def finalize(self, stages: dict, dna: DNA | None = None) -> None:
        """Resolve the per-family chain ends into one visual output."""
        if not stages:
            return
        final = OutputStage(self, dna, self.family_mode).build(stages)
        if final is not None:
            self.log.info(f'Single output: {final.name}')

    # -- pass 7 ---------------------------------------------------------

    def heal(self, passes: int = config.HEAL_PASSES) -> int:
        """Bypass any generated operator that still cannot cook.

        Some operators simply refuse arbitrary input. booleanSOP is CSG and
        needs CLOSED MANIFOLD geometry, so fed two generated SOPs it reports
        "Object A is not closed" -- measured on 4 seeds in 12 with this pool.

        A blocklist of such operators is the wrong shape, because the next pool
        brings a different one. Acting on the evidence of an actual error
        generalises to operators neither the engine nor its author has heard
        of, and a bypassed filter passes its input straight through, so the
        chain survives rather than breaking.

        Output-stage nodes are never bypassed: if the renderer or the composite
        is broken, hiding it would only turn a visible failure into a silent
        one. Those get reported instead.
        """
        if not config.HEAL_ERRORS:
            return 0

        healable = {'body', 'repair', 'converge'}
        total = 0
        for _ in range(max(1, passes)):
            found = 0
            for cell in self.cells:
                if not cell.alive or cell.role not in healable:
                    continue
                try:
                    if getattr(cell.op, 'bypass', False):
                        continue
                    message = cell.op.errors(recurse=False)
                except Exception:
                    continue
                if not message:
                    continue
                try:
                    cell.op.bypass = True
                    # Setting bypass is not enough on its own: the error stays
                    # CACHED until the operator re-cooks. Measured -- bypass
                    # alone still reported "Object A is not closed", and the
                    # same op read clean immediately after a forced cook. Same
                    # trap as a cook error surviving allowCooking=False.
                    try:
                        cell.op.cook(force=True)
                    except Exception:
                        pass
                    found += 1
                    self.log.warn(
                        f'{cell.op.name} ({cell.op.OPType}) bypassed: '
                        f'{message.strip().splitlines()[0][:70]}')
                except Exception as exc:
                    self.log.error(f'could not bypass {cell.op.name}', exc)
            total += found
            # Bypassing one node can clear an error downstream of it, so the
            # second pass is worth running; a third rarely finds anything.
            if not found:
                break

        stuck = []
        for cell in self.cells:
            if not cell.alive or cell.role in healable:
                continue
            try:
                if cell.op.errors(recurse=False):
                    stuck.append(cell.op.name)
            except Exception:
                continue
        if stuck:
            self.log.warn(f'Output stage still in error (not bypassed): {stuck[:3]}')
        if total:
            self.log.info(f'Bypassed {total} operator(s) that could not cook.')
        self.stats.healed = total
        return total

    def watch_cook(self, budget_ms: float, recent: int = 3) -> list:
        """Bypass generated nodes that cost more than ``budget_ms`` EVERY frame.

        Runs frames after the build, once the network has been cooking (see
        EmbryoEngine._schedule_cook_watch). Only nodes that cooked in the last
        ``recent`` frames count: a node that cooks once -- a movie's first load,
        a static heavy noise -- costs nothing per frame. cookTime is INCLUSIVE
        (a blurTOP pulling a 152 ms noise read 156 ms), so only the most
        UPSTREAM node over budget in a chain is blamed. CPU only: GPU cook time
        reads 0 in TD 2025.33230.
        """
        now = td.absTime.frame
        over = {}
        for cell in self.cells:
            if not cell.alive or cell.role not in ('body', 'repair', 'converge'):
                continue
            try:
                node = cell.op
                if node.isCOMP or node.bypass or now - node.cookAbsFrame > recent:
                    continue
                if float(node.cookTime) > budget_ms:
                    over[node.id] = (node, float(node.cookTime))
            except Exception:
                continue
        slow = []
        for node, ms in over.values():
            try:
                if any(src.id in over for src in node.inputs):
                    continue                    # its time is mostly its input's
                node.bypass = True
                slow.append((node.name, round(ms, 1)))
            except Exception as exc:
                self.log.error(f'could not bypass slow {node.name}', exc)
        if slow:
            self.log.warn(f'Bypassed {len(slow)} node(s) costing over Maxcookms '
                          f'{budget_ms:g} every frame: '
                          + ', '.join(f'{n} {ms} ms' for n, ms in slow[:5]))
        self.stats.slow = len(slow)
        return slow

    # -- pass 8 ---------------------------------------------------------

    def relayout(self) -> None:
        """Place each operator in the column matching its dependency depth.

        Creation order lays nodes out in a wrapping grid, which is fine while
        building but produces wires that run right-to-left wherever a row wraps
        -- and a backwards wire is the single thing that makes a generated
        network unreadable.  Depth-based columns guarantee every wire flows
        left to right, because a node always sits one column right of its
        deepest input.  Within a column, cells are grouped by family so TOP,
        CHOP and SOP chains read as separate horizontal bands.
        """
        cells = [c for c in self.cells if c.alive]
        if not cells:
            return

        by_id = {c.op.id: c for c in cells}
        depth = {op_id: 0 for op_id in by_id}
        indegree = {op_id: 0 for op_id in by_id}
        downstream: dict[int, list[int]] = {op_id: [] for op_id in by_id}

        for cell in cells:
            try:
                sources = cell.op.inputs
            except Exception:
                continue
            for source in sources:
                if source.id in by_id:
                    downstream[source.id].append(cell.op.id)
                    indegree[cell.op.id] += 1

        # Kahn's algorithm rather than a recursive walk: the graph is acyclic by
        # construction, but a parameter target could still surprise us, and a
        # cycle here must not blow the stack -- it just leaves those nodes at
        # depth 0.
        queue = [op_id for op_id, deg in indegree.items() if deg == 0]
        while queue:
            current = queue.pop()
            for target in downstream[current]:
                if depth[target] < depth[current] + 1:
                    depth[target] = depth[current] + 1
                indegree[target] -= 1
                if indegree[target] == 0:
                    queue.append(target)

        # Output-stage nodes carry an explicit column: their order comes from
        # the pipeline, not from wires. A geometryCOMP has no inputs at all, so
        # depth would place it in column 0, far left of the chain it terminates.
        graph_cells = [c for c in cells if c.layout_column is None]
        staged_cells = [c for c in cells if c.layout_column is not None]
        base = (max((depth[c.op.id] for c in graph_cells), default=-1) + 1)

        columns: dict[int, list[Cell]] = {}
        for cell in graph_cells:
            columns.setdefault(depth[cell.op.id], []).append(cell)

        # Graph cells pack densely; their row is just their order in the column.
        for column, members in columns.items():
            members.sort(key=lambda c: (c.family, c.role, c.index))
            for row, cell in enumerate(members):
                self._place_at(cell, column, row)

        # Staged cells keep the row they asked for. They are NOT repacked: the
        # double-size camera needs the cells it covers left empty, and packing
        # would close exactly the gap that keeps it clear of its neighbours.
        for cell in staged_cells:
            self._place_at(cell, base + cell.layout_column, cell.layout_row)

        # Neutral genes go in their own band below everything else, so the
        # active graph reads as one clean left-to-right chain and the inert
        # part is visibly separate rather than interleaved with it.
        dead = [c for c in cells if not c.active]
        if dead:
            deepest = 0
            for cell in cells:
                if cell.active:
                    try:
                        deepest = max(deepest, int(-cell.op.nodeY // config.LAYOUT_ROW_HEIGHT))
                    except Exception:
                        continue
            start = deepest + config.LAYOUT_DEAD_GAP
            for offset, cell in enumerate(dead):
                self._place_at(cell,
                               offset % config.LAYOUT_COLS,
                               start + offset // config.LAYOUT_COLS)

        self.log.info(f'Laid out {len(cells)} node(s) across {len(columns)} depth column(s).')

    # ------------------------------------------------------------------
    # Primitives
    # ------------------------------------------------------------------

    def _create(self, op_type: str, name: str):
        """Create a tagged operator, or return ``None`` and say why."""
        if op_type.startswith(config.COMP_GENE_PREFIX):
            # Your own COMP: grown as a copy, contents and all.
            exemplar = self.pool.exemplar_for(op_type)
            if exemplar is None:
                self.log.warn(f"'{op_type}' is not in the GenePool any more.", once=True)
                return None
            try:
                node = self.owner.copy(exemplar, name=name)
                node.tags.add(config.COMP_GENE_TAG + op_type)
            except Exception as exc:
                self.log.error(f"could not copy {exemplar.name} as '{name}'", exc)
                return None
        else:
            op_class = getattr(td, op_type, None)
            if op_class is None:
                self.log.warn(f"'{op_type}' is not a TouchDesigner operator type.", once=True)
                return None
            try:
                node = self.owner.create(op_class, name)
            except Exception as exc:
                self.log.error(f"could not create {op_type} as '{name}'", exc)
                return None
        try:
            node.tags.add(config.EMBRYO_TAG)
        except Exception:
            self.log.warn(f'could not tag {name}; it may survive the next clear.', once=True)
        if not self.animate:
            self._freeze_time(node)
        for par_name, value in (config.LIVE_PARS.get(op_type, {}).items()
                                if self.animate else ()):
            # e.g. noiseCHOP without timeslice outputs a constant, so the whole
            # CHOP branch would drive nothing and the output would sit frozen.
            try:
                setattr(node.par, par_name, value)
            except Exception:
                self.log.warn(f'could not set {op_type}.{par_name}', once=True)
        try:
            # FTE baseline: every tile shows its own live output, and every tile
            # is the same size -- an odd-sized tile reads as emphasis the author
            # did not intend.
            node.viewer = True
            node.activeViewer = False
            node.nodeWidth = config.LAYOUT_TILE_W
            node.nodeHeight = config.LAYOUT_TILE_H
        except Exception:
            pass
        return node

    def _freeze_time(self, node) -> None:
        """Pin stock time-driven expressions to their current value."""
        for par in node.pars():
            try:
                if par.mode.name == 'EXPRESSION' and 'absTime' in par.expr:
                    # Freeze to time ZERO, not to "now": freezing par.eval()
                    # gave tz 4280.2 in one build and 4280.7 thirty frames
                    # later, so the same seed rebuilt differently (and Evolve
                    # compared candidates frozen at different moments). For
                    # the stock `absTime.seconds`, 0 is exactly its t=0 value.
                    par.mode = type(par.mode).CONSTANT   # td.ParMode is not on the td module
                    par.val = 0
            except Exception as exc:
                self.log.error(f'could not freeze {node.name}.{par.name}', exc)

    def _adopt(self, node, exemplar) -> frozenset:
        """Copy the settings the user changed on a pool operator onto ``node``.

        Only constant, non-default, writable values: a clip, a text, a colour.
        Not OP references (they would point at pool siblings), pulses, or
        expressions. Returns the names copied, which metrics then leaves alone.
        A pool nobody customised copies nothing, so its results are unchanged.
        """
        if exemplar is None:
            return frozenset()
        try:
            if not exemplar.valid:
                return frozenset()
            if config.COMP_GENE_TAG + config.COMP_GENE_PREFIX + exemplar.name in node.tags:
                # A copy already carries every value; keep the custom
                # parameters you moved off their default, tune the rest.
                return frozenset(p.name for p in exemplar.customPars if not p.isDefault)
            pars = exemplar.pars()
        except Exception:
            return frozenset()
        copied = []
        for par in pars:
            try:
                if (par.isDefault or par.readOnly or par.isOP or par.isPulse
                        or par.isMomentary or par.page is None
                        or par.mode.name != 'CONSTANT'):
                    continue
                target = node.par[par.name]
                # Compare with the fresh node, not with par.default: TD creates
                # a lagCHOP/lfoCHOP with timeslice ON while its default says
                # off, so isDefault alone flagged an untouched pool as edited.
                if target is None or target.val == par.val:
                    continue
                target.val = par.val
                copied.append(par.name)
            except Exception as exc:
                self.log.warn(f'could not copy {exemplar.name}.{par.name} onto '
                              f'{node.name}: {exc}', once=True)
        self._adopt_docked(node, exemplar)
        return frozenset(copied)

    def _adopt_docked(self, node, exemplar) -> None:
        """Copy the text of the pool operator's docked DATs onto ``node``'s.

        Companions are named host + suffix (``zz_glsl_pixel``, ``rampTOP_keys``)
        on both sides, so the suffix pairs them: a glslTOP keeps YOUR shader, a
        rampTOP your colour keys. Only text/table DATs (an infoDAT is read-only
        status), and only when the text differs from what TD created -- an
        untouched pool copies nothing.
        """
        try:
            mine = {d.name[len(node.name):]: d for d in node.docked}
            theirs = list(exemplar.docked)
        except Exception:
            return
        for source in theirs:
            target = mine.get(source.name[len(exemplar.name):])
            try:
                if (target is None or source.OPType not in ('textDAT', 'tableDAT')
                        or target.OPType != source.OPType or target.text == source.text):
                    continue
                target.text = source.text
            except Exception as exc:
                self.log.warn(f'could not copy {source.name} onto {target.name}: {exc}', once=True)

    def _place(self, node, index: int) -> None:
        try:
            node.nodeX = (index % config.LAYOUT_COLS) * config.LAYOUT_COL_WIDTH
            node.nodeY = -(index // config.LAYOUT_COLS) * config.LAYOUT_ROW_HEIGHT
        except Exception:
            pass

    @staticmethod
    def _place_at(cell: Cell, column: int, row: int) -> None:
        try:
            cell.op.nodeX = column * config.LAYOUT_COL_WIDTH
            cell.op.nodeY = -row * config.LAYOUT_ROW_HEIGHT
        except Exception:
            return
        # Docked companions do not move on their own. A rampTOP auto-creates a
        # <name>_keys table; left where TD put it, it lands on top of whatever
        # the layout placed at those coordinates.
        try:
            companions = list(cell.op.docked)
        except Exception:
            return
        for index, companion in enumerate(companions):
            try:
                companion.nodeX = cell.op.nodeX + index * 20
                companion.nodeY = cell.op.nodeY - config.LAYOUT_DOCK_GAP
                companion.nodeWidth = config.LAYOUT_TILE_W
                companion.nodeHeight = config.LAYOUT_DOCK_H
                companion.viewer = True
                companion.activeViewer = False
            except Exception:
                continue

    @staticmethod
    def _free_input_connector(op):
        """The first input connector with nothing plugged into it.

        Re-read each call: TouchDesigner grows ``inputConnectors`` on
        multi-input operators as you fill them, so the free slot moves.
        """
        try:
            for connector in op.inputConnectors:
                if not len(connector.connections):
                    return connector
        except Exception:
            return None
        return None

    @staticmethod
    def _is_loose(op) -> bool:
        try:
            for connector in op.outputConnectors:
                if len(connector.connections):
                    return False
        except Exception:
            return False
        return True

    @staticmethod
    def _node_x(op) -> float:
        try:
            return float(op.nodeX)
        except Exception:
            return 0.0

    @staticmethod
    def _node_y(op) -> float:
        try:
            return float(op.nodeY)
        except Exception:
            return 0.0
