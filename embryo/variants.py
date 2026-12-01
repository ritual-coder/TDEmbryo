"""A variant browser: grow several genomes, look at them side by side, keep one.

Mutation, scoring and hill climbing are all mechanisms for *searching*. This is
the part where a person looks. Generating nine variants and picking the one you
like is how the Grasshopper original was actually used in practice, via
Galapagos, and no amount of fitness weighting substitutes for it -- the metric
knows what an empty image looks like, not what you are after today.

How the thumbnails survive
--------------------------
Each variant is grown in turn, which means ``embryoOut`` is destroyed and
rebuilt between them. A frozen ``cacheTOP`` keeps the image it captured even
after its input operator is gone -- verified, not assumed -- so the grid still
shows variant 0 while variant 8 is being built.

Only one operator is rewired per variant (the shared resolution stage); the
caches stay permanently wired to it and to the layout.
"""

from __future__ import annotations

import math

import td

from . import config
from .dna import DNA
from .log import Log


class VariantBrowser:
    """Builds the thumbnail grid and remembers which genome made each cell."""

    def __init__(self, engine):
        self.engine = engine
        #: The COMP the browser was asked to live in -- NOT where its
        #: operators go. Everything the browser builds is parked inside a
        #: dedicated base COMP so the genome network stays readable.
        self.host = engine.ownerComp
        self.log: Log = engine.log
        #: index -> DNA, so a pick can re-express what you clicked on.
        self.genomes: dict = {}
        self.scores: dict = {}

    # ------------------------------------------------------------------

    @property
    def owner(self):
        """The base COMP holding every browser operator, created on demand.

        Roughly forty operators -- a cache, a placer, a label and a composite
        per cell, plus the stage, the grid and the genome DAT -- used to sit
        directly alongside the generated network. Boxed up, the genome graph
        is the only thing left in the parent.
        """
        home = self.host.op(config.VARIANT_BASE)
        if home is None:
            home = self.host.create(td.baseCOMP, config.VARIANT_BASE)
            home.nodeX = config.LAYOUT_INFRA_X * 2
            home.nodeY = -2 * config.LAYOUT_ROW_HEIGHT
            home.nodeWidth, home.nodeHeight = 200, 150
            home.comment = ('Variant browser. Pulse Variants, read the number '
                            'on the cell you want, set Pick, pulse Pickvariant.')
            # Anything the parent already had under the old flat layout is a
            # duplicate of what goes in here now.
            self._migrate()
        return home

    def _migrate(self) -> None:
        """Remove browser operators left in the parent by an older version."""
        stale = [c for c in list(self.host.children)
                 if c.name.startswith(config.VARIANT_PREFIX)
                 or c.name == config.VARIANT_GRID]
        for node in stale:
            try:
                node.destroy()
            except Exception:
                continue
        if stale:
            self.log.info(f'Moved the variant browser into '
                          f'{config.VARIANT_BASE}; removed {len(stale)} '
                          f'operator(s) from the old flat layout.')

    def _source(self, home):
        """The inTOP that carries embryoOut across the base COMP boundary.

        A wire cannot cross into a COMP, so the browser cannot simply connect
        to embryoOut any more. The base gets an input connector instead, and
        that is the single thing rewired per variant.
        """
        node = home.op(config.VARIANT_IN)
        if node is None:
            node = home.create(td.inTOP, config.VARIANT_IN)
            node.nodeX, node.nodeY = 0, 0
        return node

    def build(self, count: int, base: DNA | None, rate: float,
              node_count: int) -> list:
        """Grow ``count`` variants and cache a thumbnail of each.

        With ``rate`` above zero each variant is a mutation of ``base``, which
        is the "more like this one" gesture. At zero they are independent
        random seeds instead -- the "show me something else entirely" gesture.
        """
        count = max(1, int(count))
        fit, caches, grid = self._infrastructure(count)
        if fit is None:
            return []
        home = self.owner

        self.genomes.clear()
        self.scores.clear()
        results = []
        was_muted = self.log.muted
        self.log.muted = True
        try:
            for index in range(count):
                if rate > 0.0 and base is not None:
                    genome = base.mutate(rate)
                else:
                    genome = DNA.from_seed(
                        self.engine.next_seed(), node_count)

                self.engine.Express(genome)
                out = self.engine.Out
                if out is None:
                    # Blank the cell: otherwise it keeps the PREVIOUS batch's
                    # thumbnail while Pick reports no variant at that number.
                    self.log.warn(f'Variant #{index} produced no image; its cell is blank.')
                    try:
                        home.inputConnectors[0].disconnect()
                        fit.cook(force=True)
                        self._capture(caches[index])
                    except Exception as exc:
                        self.log.error(f'could not blank variant #{index}', exc)
                    continue

                # Rewire only the base COMP's input: embryoOut is a new
                # operator every build, but the caches hang off `fit`, which
                # is inside the base and never moves.
                try:
                    home.inputConnectors[0].connect(out)
                    fit.cook(force=True)
                except Exception as exc:
                    self.log.error('could not attach the thumbnail stage', exc)
                    continue

                self._capture(caches[index])
                score = self.engine.Score()['score']
                self.genomes[index] = genome
                self.scores[index] = score
                results.append((index, score))

            # Each Express above replaced the current genome. Put the one we
            # started from back, or Savedna/Mutate/Variants act on the last variant.
            if base is not None:
                self.engine.Express(base)
        finally:
            self.log.muted = was_muted
            # Drop the one wire that crosses into the base. The thumbnails are
            # frozen caches, so they keep their images with no live input --
            # and destroying embryoOut makes TD heal the connection onto
            # whatever fed it, which would leave the browser quietly showing a
            # mid-chain node instead of the output.
            try:
                home.inputConnectors[0].disconnect()
            except Exception:
                pass

        self._store(results)
        if results:
            best = max(results, key=lambda r: r[1])
            self.log.info(f'{len(results)} variant(s) in {grid.name}; '
                          f'best is #{best[0]} at {best[1]:.3f}. '
                          f'Set Pick and pulse Pickvariant to keep one.')
        return results

    def genome(self, index: int) -> DNA | None:
        """The genome behind one thumbnail, surviving an extension re-init."""
        genome = self.genomes.get(int(index)) or self._recall(int(index))
        if genome is None:
            self.log.warn(f'No variant #{index}. Build some first.')
        return genome

    def pick(self, index: int) -> DNA | None:
        """Re-express the genome behind one thumbnail."""
        genome = self.genome(index)
        if genome is None:
            return None
        self.engine.Express(genome)
        self.log.info(f'Variant #{index} is now the current genome.')
        return genome

    def breed(self, first: int, second: int) -> DNA | None:
        """Cross two thumbnails' genomes; the child becomes the current genome."""
        if int(first) == int(second):
            # Crossing a genome with itself returns the same genome.
            self.log.warn(f'Breed needs two different variants; Pick and Pick2 are both {first}.')
            return None
        a, b = self.genome(first), self.genome(second)
        if a is None or b is None:
            return None
        child = a.crossover(b)
        child.lineage['variants'] = [int(first), int(second)]
        self.engine.Express(child)
        self.log.info(f'Bred variants #{first} and #{second}; the child is now the current genome.')
        return child

    # ------------------------------------------------------------------

    def _capture(self, cache) -> None:
        """Overwrite this cell's single cache slot with the current image.

        A cacheTOP whose slots are all full KEEPS them: re-activating it does
        not push a new frame in, so a second build silently redisplayed the
        first build's thumbnails. Every earlier test destroyed the caches
        beforehand and so only ever captured into an empty one, which fills
        immediately -- which is exactly why this went unnoticed.

        `replacespulse` with `replaceindex` 0 overwrites the slot outright and
        takes effect under a forced cook, where `activepulse` does not. The
        activation before it is only there to fill slot 0 the first time,
        when there is nothing to replace yet.
        """
        try:
            cache.par.active = True
            cache.cook(force=True)
            cache.par.active = False
            cache.par.replaceindex = 0
            cache.par.replacespulse.pulse()
            cache.cook(force=True)
        except Exception as exc:
            self.log.error(f'could not capture {cache.name}', exc)
        finally:
            # Freeze in a finally: if the capture half-failed, a cache left
            # active keeps following the live network, so the thumbnail would
            # silently change to whatever variant is being built next.
            try:
                cache.par.active = False
            except Exception:
                pass

    def _infrastructure(self, count: int):
        """Create (or resize) the thumbnail stage, caches and grid.

        These are NOT tagged as generated: ClearNetwork must leave them alone,
        or the browser would erase itself every time a variant is grown.
        """
        try:
            home = self.owner
            source = self._source(home)

            fit = home.op(config.VARIANT_FIT) or home.create(
                td.resolutionTOP, config.VARIANT_FIT)
            fit.par.outputresolution = 'custom'
            # Keep the output's aspect inside the thumbnail box: a square or
            # vertical Outputres squashed into 320x180 would misrepresent it.
            # The label stage places the thumb at native size, so it centres.
            box_w, box_h = config.VARIANT_THUMB
            out_w, out_h = self.engine.OutputResolution
            scale = min(box_w / out_w, box_h / out_h)
            fit.par.resolutionw = max(1, round(out_w * scale))
            fit.par.resolutionh = max(1, round(out_h * scale))
            fit.nodeX, fit.nodeY = 160, 0
            if not fit.inputs:
                fit.inputConnectors[0].connect(source)

            grid = home.op(config.VARIANT_GRID) or home.create(
                td.layoutTOP, config.VARIANT_GRID)
            grid.nodeX = 700
            grid.nodeY = 0
            grid.viewer = True
            grid.activeViewer = False
            grid.comment = 'Variant browser. Pick + Pickvariant keeps one.'
            # So the base COMP's own node tile shows the grid: the browser is
            # findable without entering it.
            try:
                home.par.opviewer = './' + config.VARIANT_GRID
                home.viewer, home.activeViewer = True, False
            except Exception:
                pass

            # A layoutTOP left on its input's resolution renders the whole grid
            # into ONE thumbnail's worth of pixels, so every cell is a
            # postage stamp. Size the canvas to the arrangement instead.
            cols = max(1, int(math.ceil(math.sqrt(count))))
            rows = max(1, int(math.ceil(count / float(cols))))
            # 'gridrows' with an exact row count, not 'horizlr' -- the
            # left-to-right modes lay everything out in ONE row regardless of
            # numrows, so nine variants came out as a single strip. And not
            # 'gridcols' either: that fills column-major, numbering the cells
            # 0,1,2 DOWN the left edge instead of across the top.
            grid.par.align = 'gridrows'
            grid.par.rowlayout = 'exact'
            grid.par.collayout = 'exact'
            # Both axes, always: leaving numcols at its default of 6 makes a
            # 'gridrows' layout spill six cells into a three-cell-wide canvas.
            grid.par.numrows = rows
            grid.par.numcols = cols
            grid.par.fit = 'fitbest'
            grid.par.outputresolution = 'custom'
            grid.par.resolutionw = cols * config.VARIANT_THUMB[0]
            cell_h = config.VARIANT_THUMB[1] + (config.VARIANT_LABEL_STRIP
                                                if config.VARIANT_LABELS else 0)
            grid.par.resolutionh = rows * cell_h
        except Exception as exc:
            self.log.error('could not build the variant browser', exc)
            return None, [], None

        # Drop operators beyond the requested count, so shrinking the grid
        # does not leave stale thumbnails behind -- and drop the filmstrip an
        # animated-preview build used to leave here. Previews were tried and
        # removed; a project that ran one still has the frames and switches
        # sitting in it, so the cleanup has to know their names.
        doomed = []
        for existing in list(home.children):
            cell, frame = self._cell_of(existing.name)
            if cell is None:
                continue
            if cell >= count or frame or existing.name.startswith(
                    config.VARIANT_PREFIX + 'Sw_'):
                doomed.append(existing)

        # Consumers before the operators they read. Destroying a filmstrip
        # frame while its switchTOP still points at it made the switch's own
        # destroy raise mid-cascade, and an earlier bare `except: continue`
        # swallowed that -- nine switches survived every build, silently.
        doomed.sort(key=lambda o: 0 if o.name.startswith(
            config.VARIANT_PREFIX + 'Sw_') else 1)
        for attempt in (1, 2):
            survivors = []
            for node in doomed:
                if not node.valid:
                    continue
                try:
                    node.destroy()
                except Exception as exc:
                    survivors.append(node)
                    if attempt == 2:
                        self.log.warn(f'could not remove {node.name}: {exc}')
            doomed = survivors
            if not doomed:
                break

        caches = []
        feeds = []
        for index in range(count):
            name = f'{config.VARIANT_PREFIX}_{index}'
            cache = home.op(name)
            if cache is None:
                cache = home.create(td.cacheTOP, name)
            try:
                cache.par.cachesize = 1
            except Exception:
                pass
            cache.nodeX = 320
            cache.nodeY = -index * 100
            cache.nodeWidth, cache.nodeHeight = 130, 90
            cache.viewer = True
            cache.activeViewer = False
            try:
                if not cache.inputConnectors[0].connections:
                    cache.inputConnectors[0].connect(fit)
            except Exception as exc:
                self.log.error(f'could not wire {name}', exc)
                continue

            # What actually goes into the grid: the thumbnail with its index
            # burned into the corner. Pick takes a number, so the number has to
            # be visible or choosing a cell is guesswork.
            feed = cache
            if config.VARIANT_LABELS:
                feed = self._label(index, cache) or cache
            feeds.append((name, feed))
            caches.append(cache)

        # Rebuild the grid's input list outright rather than topping it up.
        # Incremental de-duplication is not enough: cell N must show variant N,
        # and only an explicit order guarantees that after a count change.
        try:
            for connector in list(grid.inputConnectors):
                connector.disconnect()
            for slot, (_, feed) in enumerate(feeds):
                grid.inputConnectors[slot].connect(feed)
        except Exception as exc:
            self.log.error('could not populate the variant grid', exc)
        return fit, caches, grid

    @staticmethod
    def _cell_of(name: str):
        """(cell index, frame index) for a browser operator, or (None, None).

        Everything per-cell -- the cache, its text, placer and composite --
        answers to this, which lets one cleanup pass handle the lot.

        The frame half is vestigial but load-bearing: an abandoned animated
        preview stored a filmstrip as `embryoVar_3_f5`, and a project that ran
        one still has those operators. Recognising them is how the next build
        clears them out.
        """
        if not name.startswith(config.VARIANT_PREFIX):
            return None, None
        rest = name[len(config.VARIANT_PREFIX):]
        for prefix in ('Sw_', 'Txt_', 'Pos_', 'Lbl_', '_'):
            if not rest.startswith(prefix):
                continue
            tail = rest[len(prefix):]
            frame = 0
            if '_f' in tail:
                tail, _, suffix = tail.partition('_f')
                try:
                    frame = int(suffix)
                except ValueError:
                    return None, None
            try:
                return int(tail), frame
            except ValueError:
                return None, None
        return None, None

    def _label(self, index: int, cache):
        """Place the variant's index on an opaque strip above its thumbnail.

        Three ops, all at the same resolution so nothing gets rescaled:

        * a transformTOP drops the 320x180 thumbnail into a taller canvas at
          NATIVE size, leaving its opaque background showing as a strip;
        * a full-canvas textTOP holds the number, transparent, top-aligned;
        * a compositeTOP lays the text over the strip.

        Two earlier shapes failed. A small plate composited over the image was
        SCALED UP to fill the cell -- compositeTOP fits a smaller input to the
        output rather than placing it. A layoutTOP stack then divided the cell
        into EQUAL rows, so a 40px strip took half the height and squashed the
        picture. Only the transformTOP places without resizing.

        Each parameter is set individually. An earlier version wrapped the lot
        in one try, so a single wrong name -- textTOP's background alpha is
        `bgalpha`, while renderTOP's is `bgcolora` -- threw the whole label
        away and the grid silently fell back to unlabelled thumbnails.
        """
        width, thumb_h = config.VARIANT_THUMB
        strip = config.VARIANT_LABEL_STRIP
        height = thumb_h + strip

        def put(node, name, value):
            try:
                if node.par[name] is not None:
                    setattr(node.par, name, value)
                    return True
            except Exception:
                pass
            return False

        def node_of(suffix, kind):
            name = f'{config.VARIANT_PREFIX}{suffix}_{index}'
            found = self.owner.op(name)
            # An upgrade can find an operator of the wrong type on this name.
            # isinstance, NOT a string built from the class name: a
            # compositeTOP reports `type` as 'comp', not 'composite', so a
            # name-derived comparison destroyed and recreated the cell on
            # every single build and left orphaned wiring in the grid.
            if found is not None and not isinstance(found, kind):
                try:
                    found.destroy()
                    found = None
                except Exception:
                    pass
            return found or self.owner.create(kind, name)

        try:
            placer = node_of('Pos', td.transformTOP)
            text = node_of('Txt', td.textTOP)
            cell = node_of('Lbl', td.compositeTOP)
        except Exception as exc:
            self.log.error(f'could not create the label for variant {index}', exc)
            return None

        # The thumbnail, unscaled, pushed down by half the strip so the strip
        # ends up wholly above it. The transform's own background paints it.
        put(placer, 'outputresolution', 'custom')
        put(placer, 'resolutionw', width)
        put(placer, 'resolutionh', height)
        put(placer, 'fillmode', 'nativeres')
        put(placer, 'extend', 'zero')
        put(placer, 'tunit', 'pixels')
        put(placer, 'tx', 0)
        # Measured, not derived: a pixel translate of -strip leaves exactly
        # `strip` pixels of background above the natively-sized thumbnail.
        # (-strip/2, the offset from the centred position, moves it nowhere.)
        put(placer, 'ty', -strip)
        for channel, value in (('bgcolorr', 0.05), ('bgcolorg', 0.05),
                               ('bgcolorb', 0.08), ('bgcolora', 1.0)):
            put(placer, channel, value)
        placer.nodeX, placer.nodeY = cache.nodeX + 70, cache.nodeY
        placer.viewer = False

        put(text, 'text', str(index))
        put(text, 'fontsizex', config.VARIANT_LABEL_SIZE)
        put(text, 'alignx', 'center')
        put(text, 'aligny', 'top')
        for channel, value in (('fontcolorr', 1.0), ('fontcolorg', 1.0),
                               ('fontcolorb', 1.0), ('fontalpha', 1.0)):
            put(text, channel, value)
        if not put(text, 'bgalpha', 0.0):
            put(text, 'bgcolora', 0.0)
        put(text, 'outputresolution', 'custom')
        put(text, 'resolutionw', width)
        put(text, 'resolutionh', height)
        text.nodeX, text.nodeY = cache.nodeX + 70, cache.nodeY - 45
        text.viewer = False

        put(cell, 'operand', 'over')
        put(cell, 'outputresolution', 'custom')
        put(cell, 'resolutionw', width)
        put(cell, 'resolutionh', height)
        cell.nodeX, cell.nodeY = cache.nodeX + 150, cache.nodeY
        cell.viewer = False

        try:
            # Input 0 is the TOP layer in a compositeTOP: wiring the opaque
            # placer there hid the number completely.
            if len(cell.inputs) < 2:
                cell.inputConnectors[0].connect(text)
                cell.inputConnectors[len(cell.inputConnectors) - 1].connect(placer)
            if not placer.inputs:
                placer.inputConnectors[0].connect(cache)
        except Exception as exc:
            self.log.error(f'could not assemble the label for variant {index}', exc)
            return None
        return cell

    def _store(self, results: list) -> None:
        """Persist the genomes so a pick survives an extension re-init."""
        dat = self.owner.op(config.VARIANT_DAT)
        if dat is None:
            try:
                dat = self.owner.create(td.textDAT, config.VARIANT_DAT)
                dat.nodeX = config.LAYOUT_INFRA_X * 2
                dat.nodeY = -4 * config.LAYOUT_ROW_HEIGHT
                dat.viewer = False
            except Exception:
                return
        try:
            import json
            dat.text = json.dumps({
                str(i): {'score': self.scores.get(i), 'dna': self.genomes[i].to_dict()}
                for i, _ in results
            })
        except Exception as exc:
            self.log.error('could not store the variant genomes', exc)

    def _recall(self, index: int) -> DNA | None:
        dat = self.owner.op(config.VARIANT_DAT)
        if dat is None or not (dat.text or '').strip():
            return None
        try:
            import json
            entry = json.loads(dat.text).get(str(index))
            return DNA.from_dict(entry['dna']) if entry else None
        except Exception as exc:
            self.log.error('could not read the stored variants', exc)
            return None
