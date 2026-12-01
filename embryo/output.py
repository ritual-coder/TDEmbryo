"""The output stage: three family chains in, one image out.

Converging each operator family to its own null is only half a result.  In
TouchDesigner the three families are not peers:

* a **TOP** is already an image,
* a **SOP** is geometry, and stays invisible until something renders it,
* a **CHOP** is control signal and is never visual at all.

So a network that ends in three nulls has not actually produced anything -- it
has produced one picture, one thing that could become a picture, and a set of
numbers.  This module resolves them into a single ``embryoOut`` TOP:

    SOP chain  -> selectSOP inside a geometryCOMP -> renderTOP ---+
                                                                  +-> composite -> transform -> OUT
    TOP chain  ----------------------------------------------------+
    CHOP chain -> clamp -> drives the transform (and the camera)

The CHOP branch earns its place by *driving* rather than by being displayed,
which is what a control signal is for.
"""

from __future__ import annotations

import math

import td

from . import config
from .dna import BRIDGE_FEEDBACK, BRIDGE_MATERIAL, MODULATION_STYLE, derive, derive_unit
from .metrics import gesture_channels, styled_expression


class OutputStage:
    """Builds the final render/composite chain onto the per-family stages."""

    def __init__(self, builder, dna=None, mode: str = config.DEFAULT_FAMILY_MODE):
        self.builder = builder
        self.owner = builder.owner
        self.log = builder.log
        self.dna = dna
        self.mode = mode
        self.made: list = []
        #: ids of family->TOP converters; _combine screens them instead of
        #: laying them over, since their alpha is data, not coverage.
        self.converted: set = set()
        #: Geometry measurements taken in _frame().
        self._extent = 1.0
        self._radius = 0.87

    # ------------------------------------------------------------------

    def build(self, stages: dict):
        """``stages`` maps family -> chain-end operator.  Returns the final TOP.

        Every family that can become visible is resolved into a TOP source, and
        the sources are then composited together. Geometry (SOP and POP) shares
        one geometryCOMP, so a mesh and a point cloud light as a single scene
        rather than as two unrelated pictures.
        """
        self.made = []
        column = 0

        drive = self._build_drive(stages.get('CHOP'), column)
        if drive is not None:
            column += 1

        sources = []
        if stages.get('TOP') is not None:
            sources.append(self._feedback(stages['TOP'], column) or stages['TOP'])

        # Geometry: whichever of SOP/POP is not being rasterised instead.
        geometry, rasterised = self._split_geometry(stages)
        render = self._build_render(geometry, column)
        if render is not None:
            sources.append(render)
            column += 3

        # Families routed straight to a TOP rather than through the renderer.
        for family, stage in rasterised:
            converted = self._convert_to_top(family, stage, column)
            if converted is not None:
                sources.append(converted)
                column += 1

        if self.mode == config.FAMILY_MODE_CONVERT:
            extra = self._convert_extras(stages, column)
            sources.extend(extra)
            column += len(extra)

        visual = self._combine(sources, column)
        if visual is None:
            self.log.warn('Nothing visual to output: no TOP chain and no geometry.')
            return None
        column += 1

        visual = self._fit(visual, column)
        column += 1

        self._spin_geometry(drive)

        final = self._terminate(visual, column)
        return final

    # ------------------------------------------------------------------

    def _split_geometry(self, stages: dict):
        """Decide, per geometry family, render versus rasterise.

        Both are legal for a POP -- ``poptoTOP`` draws the raw point data while
        the renderer lights it as a scene, and the two look nothing alike -- so
        a route gene picks -- in 'convert' mode only; 'render' always renders.
        SOP has no one-hop path to a TOP at all (there is no soptoTOP), so it
        always renders.
        """
        geometry, rasterised = [], []
        for index, family in enumerate(config.GEOMETRY_FAMILIES):
            stage = stages.get(family)
            if stage is None:
                continue
            can_rasterise = (self.mode == config.FAMILY_MODE_CONVERT
                             and family in config.TO_TOP_CONVERTERS)
            gene = self.dna.route_gene(index) if self.dna is not None else 0
            if can_rasterise and gene % 2:
                rasterised.append((family, stage))
            else:
                geometry.append((family, stage))
        if self.mode == config.FAMILY_MODE_SEPARATE:
            return [], []
        return geometry, rasterised

    def _convert_to_top(self, family: str, stage, column: int):
        """One-hop conversion of a family's chain end into an image."""
        spec = config.TO_TOP_CONVERTERS.get(family)
        if spec is None or stage is None:
            return None
        op_type, par_name = spec
        node = self._make(op_type, f'{config.CONVERTER_PREFIX}_{family}',
                          column, 0, role='output')
        if node is None:
            return None
        try:
            # ParCollection supports item READS but not item assignment --
            # setattr is the write path.
            setattr(node.par, par_name, node.relativePath(stage))
            self._size_converter(node)
            self.converted.add(node.id)
            self.log.info(f'{family} chain rasterised to a TOP via {op_type}.')
        except Exception as exc:
            self.log.error(f'could not convert {family} to a TOP', exc)
            return None
        return node

    def _convert_extras(self, stages: dict, column: int) -> list:
        """Convert mode only: families that are not visual on their own.

        A CHOP is DRAWN here as well as driving -- never instead. It is the only
        thing animating the network, so consuming it into the picture and
        leaving nothing to modulate with would be a bad trade.
        """
        extra = []
        offset = 0

        chop_stage = stages.get('CHOP')
        if chop_stage is not None:
            gene = self.dna.route_gene(2) if self.dna is not None else 0
            if (gene % 1000) / 1000.0 < config.CHOP_DRAW_CHANCE:
                drawn = self._drawable_drive(column + offset) or chop_stage
                node = self._convert_to_top('CHOP', drawn, column + offset)
                if node is not None:
                    extra.append(node)
                    offset += 1

        dat_stage = stages.get('DAT')
        chain = config.TO_TOP_CHAINS.get('DAT')
        if dat_stage is not None and chain:
            node = self._convert_chain('DAT', dat_stage, chain, column + offset)
            if node is not None:
                extra.append(node)
                offset += 1
        return extra

    def _drawable_drive(self, column: int):
        """The drive remapped from -1..1 to 0..0.5, ready to be drawn.

        Draw the drive, not the raw chain end: that ran to -56 in tests and
        blacked out the frame. And remap rather than clip: a drive sitting
        below zero (seed 22: -0.97..-0.34 on every channel) was invisible.
        A 0.5 ceiling keeps the 'screen' blend from washing the picture out.
        """
        drive = self.owner.op(config.DRIVE_CHOP)
        if drive is None:
            return None
        node = self._make('mathCHOP', f'{config.CONVERTER_PREFIX}_CHOP_range',
                          column, 1, role='output')
        if node is None:
            return None
        try:
            node.inputConnectors[0].connect(drive)
            node.par.fromrange1, node.par.fromrange2 = -1.0, 1.0
            node.par.torange1, node.par.torange2 = 0.0, 0.5
        except Exception as exc:
            self.log.error('could not remap the drive for drawing', exc)
            return None
        return node

    def _convert_chain(self, family: str, stage, chain, column: int):
        """Multi-hop conversion, for families with no direct route to a TOP."""
        current = stage
        for step, (op_type, par_name) in enumerate(chain):
            node = self._make(op_type, f'{config.CONVERTER_PREFIX}_{family}_{step}',
                              column + step, 0, role='output')
            if node is None:
                return None
            try:
                setattr(node.par, par_name, node.relativePath(current))
                self._size_converter(node)
            except Exception as exc:
                self.log.error(f'could not convert {family} step {step}', exc)
                return None
            current = node
        self.converted.add(current.id)
        self.log.info(f'{family} chain reached a TOP in {len(chain)} hop(s).')
        return current

    @staticmethod
    def _size_converter(node) -> None:
        """Give a converter a size that shows its data.

        A choptoTOP's natural image is channels x samples -- 1x10 for a typical
        drive. Pinned to the output resolution, those ten pixels sat in one
        corner and the rest was black padding (measured: mean 0.0 on every
        sample). Left native, the composite stretches it across the frame.
        An 8-bit FIXED format bounds values to 0..1. The `clamp` toggle does
        not: measured on 2025.33230 it left -54 in the float output, and a
        negative value under 'screen' blacks out the frame.

        A poptoTOP is left alone: its output resolution is DISABLED (its image
        is a data texture sized by the point count, 3x3 in tests), so pinning
        it did nothing. The composite stretches it like the CHOP image.
        """
        if node.OPType == 'choptoTOP':
            node.par.format = 'rgba8fixed'

    def _build_drive(self, stage_chop, column: int):
        """Fold the CHOP chain into a usable [-1, 1] band.

        The generated chain has randomised amplitudes, so its raw values can be
        anything -- measured on real runs: -1.5, 3.0, 5.8.  Feeding that into a
        rotation angle throws the image (or the camera) into nonsense.

        Two approaches were tried and rejected before this one:

        * **Clamping** pins any signal that mostly sits outside the band to a
          constant +/-1, so the drive goes rigid and the output stops moving
          even though the CHOP is live.
        * **Range-mapping calibrated at build time** needs the signal's
          magnitude, and a single sample taken mid-build is measured before the
          chain has settled -- it read 0.16 for a channel that then ran to 5.8,
          and the "normaliser" amplified by 6x.

        Zigzag folding needs no calibration and cannot saturate: values reflect
        back and forth between the limits, so the output stays bounded AND
        keeps every bit of the input's variation.
        """
        feeds = [f for f in (stage_chop, self._external_drive(column), self._knob_drive(column))
                 if f is not None]
        if not feeds:
            return None
        feed = feeds[0]
        if len(feeds) > 1:
            # 'unique' renames a clash (two chan1) instead of dropping one.
            feed = self._make('mergeCHOP', config.DRIVE_MERGE, column, 1, role='drive')
            if feed is None:
                return None
            try:
                feed.par.duplicate = 'unique'
                for index, source in enumerate(feeds):
                    feed.inputConnectors[index].connect(source)
            except Exception as exc:
                self.log.error('could not merge your Drivechop / Knobs into the drive', exc)
                return None
        drive = self._make('limitCHOP', config.DRIVE_CHOP, column, 0, role='drive')
        if drive is None:
            return None
        try:
            drive.par.type = 'zigzag'
            drive.par.min = -1.0
            drive.par.max = 1.0
            drive.inputConnectors[0].connect(feed)
        except Exception as exc:
            self.log.error('could not build the CHOP drive', exc)
            return None
        return drive

    def _knob_drive(self, column: int):
        """Knob1..N on the Embryo COMP as drive channels knob1..N, or None.

        A knob's 0..1 is read as -1..1, the drive's own band, so a knob sweeps
        each parameter it drives across its whole modulation range.
        """
        count = self.builder.knob_count
        if count <= 0:
            return None
        node = self._make('constantCHOP', config.DRIVE_KNOBS, column, 3, role='drive')
        if node is None:
            return None
        try:
            node.seq.const.numBlocks = count
            for i in range(count):
                node.par[f'const{i}name'].val = f'knob{i + 1}'
                node.par[f'const{i}value'].expr = f"parent().par.Knob{i + 1} * 2 - 1"
        except Exception as exc:
            self.log.error('could not read the Knobs into the drive', exc)
            return None
        self.log.info(f'Drive includes {count} knob(s).')
        return node

    def _external_drive(self, column: int):
        """Pull the user's Drivechop into this COMP, or None if none is set."""
        source = self.builder.drive_source
        if source is None:
            return None
        node = self._make('selectCHOP', config.DRIVE_IN, column, 2, role='drive')
        if node is None:
            return None
        try:
            node.par.chops = node.relativePath(source)
        except Exception as exc:
            self.log.error(f'could not read Drivechop {source}', exc)
            return None
        self.log.info(f'Drive includes your CHOP {source.path} ({source.numChans} channel(s)).')
        return node

    def _build_render(self, geometry: list, column: int):
        """Render every geometry family into one image.

        A geometryCOMP has no input connectors -- geometry cannot be wired in
        from outside, it has to live inside the COMP. So each family's chain end
        is pulled in by its own selector placed within the geo: a selectSOP for
        SOP, a selectPOP for POP. Verified that one geo holds both at once, each
        flagged for render, and lights them as a single scene.

        Note the selectors do not share a parameter name -- selectSOP takes
        ``sops``, selectPOP takes ``pop`` -- which is why the mapping is a table
        rather than a formatted string.
        """
        if not geometry:
            return None

        geo = self._make('geometryCOMP', config.RENDER_GEO, column, 0, role='render')
        cam = self._make('cameraCOMP', config.RENDER_CAM, column, 2, role='render')
        light = self._make('lightCOMP', config.RENDER_LIGHT, column, 4, role='render')
        if geo is None or cam is None or light is None:
            return None

        try:
            # A freshly created geometryCOMP is NOT empty: TouchDesigner ships
            # it with a stock torus inside, already flagged display+render.
            # Leave it on and the render shows TD's torus on top of the
            # generated geometry, which looks exactly like a framing bug.
            selector_names = {nm for nm, _ in config.GEOMETRY_SELECTORS.values()}
            stock = 0
            for child in geo.children:
                if child.OPType in selector_names:
                    continue
                try:
                    child.display = False
                    child.render = False
                    stock += 1
                except Exception:
                    continue
            if stock:
                self.log.info(f'Disabled {stock} stock child(ren) inside {geo.name}.')
        except Exception as exc:
            self.log.error('could not clear the stock geometry', exc)

        pulled = []
        for row, (family, stage) in enumerate(geometry):
            spec = config.GEOMETRY_SELECTORS.get(family)
            if spec is None:
                continue
            op_type, par_name = spec
            try:
                select = geo.create(getattr(td, op_type), f'sel{family.lower()}')
                setattr(select.par, par_name, select.relativePath(stage))
                select.display = True
                select.render = True
                select.viewer = True
                select.activeViewer = False
                select.nodeX, select.nodeY = 0, -row * 130
                pulled.append(family)
            except Exception as exc:
                self.log.error(f'could not pull the {family} chain into {geo.name}', exc)
        if not pulled:
            return None
        self.log.info(f'Geometry rendered from: {", ".join(pulled)}.')

        self._assign_material(geo, self._texture_source(), column)
        self._frame(geo, cam, [stage for _, stage in geometry])

        try:
            cam.nodeWidth = 2 * config.LAYOUT_TILE_W
            cam.nodeHeight = 2 * config.LAYOUT_TILE_H
        except Exception as exc:
            self.log.error('could not size the camera tile', exc)

        try:
            light.par.lighttype = 'point'
            reach = max(self._extent, 1e-3) * 2.0
            light.par.tx = 0.6 * reach
            light.par.ty = 0.8 * reach
            light.par.tz = 1.0 * reach
        except Exception as exc:
            self.log.error('could not place the light', exc)

        render = self._make('renderTOP', config.RENDER_TOP, column + 2, 0, role='render')
        if render is None:
            return None
        try:
            render.par.geometry = render.relativePath(geo)
            render.par.camera = render.relativePath(cam)
            render.par.lights = render.relativePath(light)
            render.par.bgcolora = 0.0
            render.par.outputresolution = 'custom'
            render.par.resolutionw, render.par.resolutionh = self.builder.output_resolution
        except Exception as exc:
            self.log.error('could not configure the renderTOP', exc)
        return render

    def _texture_slots(self, mat):
        """Every TOP-accepting parameter on this material.

        Read off the live operator rather than from a hardcoded table, so the
        engine keeps working if Derivative adds or renames maps.
        """
        try:
            return [p.name for p in mat.pars()
                    if p.isOP and p.style == 'TOP'
                    and p.name not in config.MAT_SKIP_SLOTS]
        except Exception:
            return []

    def _texture_source(self):
        """A TOP safe to use as a texture.

        Must not be anything the renderer produces: feeding the render's own
        output back into the material of the geometry it renders is a cook
        dependency loop. Output-stage nodes are excluded by role, and at the
        point this runs the composite, fit and out nodes do not exist yet
        either -- so the candidates are the TOP chain end and ordinary body
        TOPs, none of which the renderer can reach.
        """
        stage = self.builder.stages.get('TOP') if self.builder.stages else None
        candidates = [stage] if stage is not None else []
        candidates += [c.op for c in self.builder.cells
                       if c.alive and c.active and c.family == 'TOP' and c.role == 'body']
        return candidates or None

    def _feedback(self, image, column: int):
        """Bridge: run the TOP chain through a damped feedback loop.

        image -> embryoTrail (lighten-MAXIMUM of the new frame and the faded,
        drifted previous one); a feedbackTOP reads embryoTrail back a frame
        later. Maximum can never exceed its brightest input and the fade is
        below 1, so the loop cannot run away to white or blow up -- old frames
        only ever decay. Off until mutated (bridge gene 2), then on with
        probability Bridgechance; decay, zoom and turn come from the gene.
        """
        gene = self.dna.bridge_gene(BRIDGE_FEEDBACK) if self.dna is not None else 0
        if not gene or derive_unit(gene, 'on') >= self.builder.bridge_chance:
            return None
        fb = self._make('feedbackTOP', config.FEEDBACK_TOP, column, 8, role='output')
        fade = self._make('levelTOP', config.FEEDBACK_FADE, column, 9, role='output')
        drift = self._make('transformTOP', config.FEEDBACK_DRIFT, column, 10, role='output')
        trail = self._make('compositeTOP', config.FEEDBACK_TRAIL, column, 11, role='output')
        if None in (fb, fade, drift, trail):
            return None
        try:
            fb.inputConnectors[0].connect(image)          # the frame it resets to
            fade.inputConnectors[0].connect(fb)
            drift.inputConnectors[0].connect(fade)
            trail.inputConnectors[0].connect(image)       # new frame...
            trail.inputConnectors[1].connect(drift)       # ...lightens the old one
            trail.par.operand = 'maximum'
            fade.par.opacity = 0.80 + 0.17 * derive_unit(gene, 'decay')     # 0.80-0.97
            drift.par.extend = 'zero'                     # edges fade out, never smear
            zoom = 1.0 + 0.06 * (derive_unit(gene, 'zoom') - 0.5)           # 0.97-1.03
            drift.par.sx = drift.par.sy = zoom
            drift.par.rotate = 6.0 * (derive_unit(gene, 'turn') - 0.5)      # +-3 degrees
            fb.par.top = fb.relativePath(trail)
            # Float, not 8-bit: at 8 bits a fading value 4/255 * 0.895 rounds
            # back to 4/255, and a ghost of the old image never went away
            # (measured: stuck at 0.0157 with black input).
            for node in (fb, fade, drift, trail):
                node.par.format = 'rgba16float'
        except Exception as exc:
            self.log.error('could not build the feedback bridge', exc)
            return None
        self.log.info('Bridge: feedback loop on the TOP chain (trails).')
        return trail

    def _bridge_material(self, column: int):
        """Insert a MAT for the generated image to live on, if the genome says so.

        Off unless the genome's material bridge gene has been mutated (0 = never
        mutated), and then on with probability Bridgechance -- so every seed and
        every older genome keeps the exact look it had. Returns the new cell.
        """
        gene = self.dna.bridge_gene(BRIDGE_MATERIAL) if self.dna is not None else 0
        if not gene or derive_unit(gene, 'on') >= self.builder.bridge_chance:
            return None
        types = [t for t in config.BRIDGE_MATERIALS if getattr(td, t, None) is not None]
        if not types:
            return None
        op_type = types[derive(gene, 'type') % len(types)]
        node = self._make(op_type, config.BRIDGE_MAT, column, 6, role='render')
        if node is None:
            return None
        self.log.info(f'Bridge: inserted {op_type} so a generated TOP textures the geometry.')
        return next(c for c in self.builder.cells if c.op is node)

    def _assign_material(self, geo, textures, column: int = 0) -> None:
        """Give the geometry a material, and give the material a texture.

        A MAT is not part of the data flow at all -- no output connector, no
        conversion in either direction -- so it can only ever be ASSIGNED. And a
        geometryCOMP has exactly ONE material slot, so surplus MATs in the pool
        stay neutral however many are generated.

        Choice is biased towards materials that can actually carry a texture: a
        wireframeMAT has no TOP slot at all, so picking it throws away the one
        remaining way for the generated image to reach the geometry.
        """
        if not config.MAT_ASSIGN:
            return
        mats = [c for c in self.builder.cells
                if c.alive and c.family == 'MAT' and c.role == 'body']
        bridge_slot = None
        if not mats:
            # The pool comes first; only a pool without MATs may get a bridge.
            bridge = self._bridge_material(column)
            if bridge is None:
                return
            mats = [bridge]
            bridge_slot = config.BRIDGE_MATERIALS[bridge.op.OPType]

        texturable = [c for c in mats if self._texture_slots(c.op)]
        pool = texturable or mats
        gene = self.dna.route_gene(3) if self.dna is not None else 0
        chosen = pool[gene % len(pool)]

        try:
            geo.par.material = geo.relativePath(chosen.op)
            chosen.active = True
        except Exception as exc:
            self.log.error('could not assign a material', exc)
            return

        spare = len(mats) - 1
        note = f'; {spare} spare MAT(s) unused' if spare else ''
        if not texturable:
            note += ' (no material in the pool accepts a texture)'
        self.log.info(f'Material {chosen.op.name} ({chosen.op.OPType}) '
                      f'assigned to {geo.name}{note}.')

        if not config.MAT_TEXTURE or not textures:
            return
        slots = self._texture_slots(chosen.op)
        if not slots:
            return
        slot_gene = self.dna.route_gene(4) if self.dna is not None else 0
        slot = bridge_slot or slots[derive(slot_gene, 'matslot', chosen.op.OPType) % len(slots)]
        source = textures[derive(slot_gene, 'mattex') % len(textures)]
        try:
            setattr(chosen.op.par, slot, chosen.op.relativePath(source))
            self.log.info(f'Texture {source.name} -> {chosen.op.name}.{slot} '
                          f'(the generated image becomes the surface).')
        except Exception as exc:
            self.log.error(f'could not texture {chosen.op.name}.{slot}', exc)

    def _frame(self, geo, cam, stages: list) -> None:
        """Aim and distance the camera from the geometry's actual bounds.

        A fixed camera distance cannot work here: the geometry is generated, so
        its size is unknown until it exists -- a run that happens to produce a
        large mesh fills the frame and clips, a small one becomes a dot.
        ``bounds()`` cooks the chain and reports centre and size, which is
        everything needed to frame it properly.

        Note what is NOT used: ``par.lookat``.  Aiming with lookat OVERRIDES the
        camera's own rotation, so it silently fights anything driving rx/ry --
        which is why the spin is applied to the geometry instead.  Setting the
        geometry's PIVOT to its centroid makes that a spin in place rather than
        an orbit (TD transforms as translate-after-rotate, so without the pivot
        an off-centre mesh swings around the origin instead of turning).
        """
        centre = (0.0, 0.0, 0.0)
        extent = 1.0
        radius = 0.87
        try:
            # Union of every geometry family in the scene, so a mesh and a point
            # cloud are framed together rather than one of them falling outside.
            lo = [float('inf')] * 3
            hi = [float('-inf')] * 3
            for stage in stages:
                b = stage.bounds()
                for axis, (mn, mx) in enumerate(((b.min.x, b.max.x),
                                                 (b.min.y, b.max.y),
                                                 (b.min.z, b.max.z))):
                    lo[axis] = min(lo[axis], mn)
                    hi[axis] = max(hi[axis], mx)
            if any(v == float('inf') for v in lo):
                raise ValueError('no measurable geometry')
            centre = tuple((lo[i] + hi[i]) * 0.5 for i in range(3))
            size = tuple(max(hi[i] - lo[i], 0.0) for i in range(3))
            extent = max(size)
            if not extent or extent != extent:      # zero or NaN
                extent = 1.0
                size = (1.0, 1.0, 1.0)
            radius = 0.5 * math.sqrt(sum(v * v for v in size))
        except Exception as exc:
            self.log.warn(f'could not measure the geometry; using a default frame ({exc}).')
        self._extent = extent
        self._radius = max(radius, 1e-3)

        try:
            geo.par.px, geo.par.py, geo.par.pz = centre
        except Exception as exc:
            self.log.error('could not set the geometry pivot', exc)

        try:
            fov = float(cam.par.fov.eval()) or 45.0
            # Frame the bounding SPHERE, not the box: the geometry spins, and a
            # box that fits head-on pokes out of frame once it turns 45 degrees.
            # The sphere radius is rotation-invariant, so the framing holds for
            # every angle the CHOP drive reaches.
            #
            # Fit the NARROWER view. The camera's fov is horizontal (TD's
            # default 'horzfov'), so a wide frame is limited vertically: forced
            # to ~5:1, 8 of 10 seeds clipped top and bottom before this.
            width, height = self.builder.output_resolution
            half_h = math.radians(fov) * 0.5
            half_v = math.atan(math.tan(half_h) * height / width)
            distance = self._radius / math.sin(min(half_h, half_v))
            distance *= config.RENDER_FRAME_MARGIN
            cam.par.tx, cam.par.ty = centre[0], centre[1]
            cam.par.tz = centre[2] + distance
            cam.par.near = max(distance * 0.01, 0.001)
            cam.par.far = distance * 10.0
            self.log.info(f'Framed geometry: extent {extent:.2f}, '
                          f'radius {self._radius:.2f}, camera at {distance:.2f}.')
        except Exception as exc:
            self.log.error('could not place the camera', exc)

    def _combine(self, sources: list, column: int):
        """Composite every visual source into one image.

        There can now be several: the TOP chain, a render of the geometry, and
        any family rasterised straight to a TOP. They are chained through
        compositeTOPs rather than assumed to be exactly two.
        """
        sources = [s for s in sources if s is not None]
        if not sources:
            return None
        if len(sources) == 1:
            return sources[0]

        current = sources[0]
        for index, nxt in enumerate(sources[1:]):
            mix = self._make('compositeTOP', f'{config.MIX_TOP}_{index}'
                             if index else config.MIX_TOP,
                             column, index, role='output')
            if mix is None:
                return current
            try:
                # A converted CHOP/DAT/POP image is data with alpha 1 (or raw
                # data in alpha): laid 'over', it hid the picture outright.
                # 'screen' adds its bright values and leaves black untouched.
                mix.par.operand = 'screen' if nxt.id in self.converted else 'over'
                # Pin the size where the branches MERGE. A composite left on
                # 'useinput' adopts the SMALLER input, so a 1280x720 render over
                # a 256x256 generated chain silently comes out at 256x256.
                mix.par.outputresolution = 'custom'
                mix.par.resolutionw, mix.par.resolutionh = self.builder.output_resolution
                # Input 0 is the foreground: later sources sit ON earlier ones.
                mix.inputConnectors[0].connect(nxt)
                mix.inputConnectors[1].connect(current)
            except Exception as exc:
                self.log.error('could not composite the visual sources', exc)
                return current
            current = mix
        self.log.info(f'Composited {len(sources)} visual source(s).')
        return current

    def _fit(self, visual, column: int):
        """Resample to the declared output resolution.

        Without this the output size is an accident of the pool: a genome whose
        pool happens to contain SOPs gets 1280x720 from the render branch, and
        one without them falls through at whatever the generated TOP chain
        produced -- 256x256, because that is the TouchDesigner default for a
        noiseTOP. Same engine, same settings, silently different output.

        A resolutionTOP is the right operator here. Pinning ``outputresolution``
        on the transformTOP instead only enlarges the CANVAS, leaving the image
        at its original size inside a bigger, mostly empty frame.
        """
        fit = self._make('resolutionTOP', config.FIT_TOP, column, 0, role='output')
        if fit is None:
            return visual
        try:
            fit.inputConnectors[0].connect(visual)
            fit.par.outputresolution = 'custom'
            fit.par.resolutionw, fit.par.resolutionh = self.builder.output_resolution
        except Exception as exc:
            self.log.error('could not fit the output resolution', exc)
            return visual
        return fit

    def _spin_geometry(self, drive) -> None:
        """Turn the rendered geometry from the CHOP chain.

        This is the one piece of motion that cannot come from the modulation
        pass: the geometryCOMP belongs to the output stage, not to the genome,
        so metric genes never touch it. Everything else in the network is
        animated in place by its own parameters.

        The geometry is spun rather than the camera because ``par.lookat``
        would override camera rotation anyway -- see :meth:`_frame`.
        """
        if drive is None or not self.builder.animate:
            return
        geometry = self.owner.op(config.RENDER_GEO)
        if geometry is None:
            return
        try:
            channels = [c.name for c in drive.chans()]
        except Exception:
            channels = []
        if not channels:
            self.log.info('CHOP chain produced no channels; geometry stays still.')
            return
        # Channels are genome-picked rather than fixed at 0 and 1: with a wide
        # drive those two channels would always carry the geometry as well as
        # their share of the modulated parameters, and the spin would be locked
        # to whatever they happen to do.
        #
        # These two bindings sit OUTSIDE the even distribution that
        # MetricAssigner.bind_modulation performs -- the geometry belongs to the
        # output stage, not to the genome, so metrics never see it.
        # Derive from the genome, not from constant strings: hashing
        # ('embryoGeo', 'rx') gives the same answer every build, so the spin
        # would land on the same channel index for every seed and only appear
        # to vary because the channel COUNT changes.
        gene = 0
        for cell in self.builder.cells:
            if cell.role == 'body':
                gene = cell.topology_gene
                break
        # A styled genome spins with a shape and depth like any other animated
        # parameter, and on its gesture's channels so it turns WITH them.
        style = self.dna.bridge_gene(MODULATION_STYLE) if self.dna is not None else 0
        pool = gesture_channels(channels, style) if style else channels
        for index, par_name in enumerate(('rx', 'ry')):
            channel = pool[derive(gene, 'spin', par_name, index) % len(pool)]
            try:
                geometry.par[par_name].expr = (
                    styled_expression(config.DRIVE_CHOP, channel,
                                      derive(style, 'spin', par_name), -180.0, 180.0, 0.0)
                    if style else
                    f"(op('{config.DRIVE_CHOP}')['{channel}'] or 0) * 180")
            except Exception as exc:
                self.log.error(f'could not spin the geometry on {par_name}', exc)

    def _terminate(self, visual, column: int):
        """The single visual output everything funnels into."""
        out = self._make('nullTOP', config.FINAL_OUT_NAME, column, 0, role='output')
        if out is None:
            return visual
        try:
            out.inputConnectors[0].connect(visual)
            out.comment = 'The output. Everything upstream converges here.'
        except Exception as exc:
            self.log.error('could not terminate the output chain', exc)
        return out

    # ------------------------------------------------------------------

    def _make(self, op_type: str, name: str, column: int, row: int, role: str):
        """Create a tagged, tracked output-stage operator."""
        node = self.builder._create(op_type, name)
        if node is None:
            return None
        cell = self.builder.track(node, role=role, mutable=False)
        cell.layout_column = column
        cell.layout_row = row
        self.made.append(node)
        return node
