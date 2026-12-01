"""Tunable constants and safety tables for the Embryo engine.

Everything here is data, not behaviour.  If you want to teach Embryo about a
new operator family or protect a new parameter from mutation, this is the only
file you need to touch.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Node identity
# ---------------------------------------------------------------------------

#: Every operator Embryo creates carries this tag.  Clearing the network keys
#: off the tag rather than the name, so renaming schemes can never strand nodes.
EMBRYO_TAG = 'embryoGenerated'

NODE_PREFIX = 'embryoNode'
GEN_PREFIX = 'embryoGen'
CONVERGE_PREFIX = 'embryoConverge'

#: Per-family chain ends.  These are INTERMEDIATE: a TOP is an image, a SOP is
#: geometry that still has to be rendered, and a CHOP is control signal that is
#: not visual at all.  Only :data:`FINAL_OUT_NAME` is the result.
STAGE_PREFIX = 'embryoStage'

#: The single visual output of the whole network.  Always a nullTOP.
FINAL_OUT_NAME = 'embryoOut'

#: Operators of the output stage that turns the per-family chains into one image.
RENDER_GEO = 'embryoGeo'
RENDER_CAM = 'embryoCam'
RENDER_LIGHT = 'embryoLight'
RENDER_TOP = 'embryoRender'
MIX_TOP = 'embryoMix'
FIT_TOP = 'embryoFit'

#: Retired. The output used to end in a transformTOP driven by the CHOP chain,
#: back when that was the ONLY way CHOPs could reach the result. Now that
#: modulation is distributed across the graph the motion comes from the nodes
#: themselves, and a transform on top just slides the whole picture around.
#: The name is kept so ClearNetwork still sweeps ones built by older versions.
ANIM_TOP = 'embryoAnim'
DRIVE_CHOP = 'embryoDrive'
#: The user's own CHOP (the Drivechop parameter) pulled into the COMP -- a wire
#: cannot cross a COMP boundary -- and its merge with the generated chain.
DRIVE_IN = 'embryoDriveIn'
DRIVE_MERGE = 'embryoDriveMerge'
#: Knob1..KnobN on the Embryo COMP, read into the drive by a constantCHOP.
DRIVE_KNOBS = 'embryoKnobs'
KNOB_COUNT = 8
#: Your own operators (the Sources parameter) pulled in as genome inputs:
#: family -> (select operator, its OP parameter).
SOURCE_PREFIX = 'embryoIn'
SOURCE_SELECT = {
    'TOP': ('selectTOP', 'top'),
    'CHOP': ('selectCHOP', 'chops'),
    'SOP': ('selectSOP', 'sops'),
    'POP': ('selectPOP', 'pop'),
    'DAT': ('selectDAT', 'dat'),
}
#: A GenePool COMP with in/out operators inside is ONE gene, grown as a copy
#: with its contents. Its pool type is this prefix + the COMP's name, and the
#: copy carries a tag with the same key so its spec can be found again.
COMP_GENE_PREFIX = 'comp:'
COMP_GENE_TAG = 'embryoGene='
ANALYZER_NAME = 'embryoAnalyzer'

#: Name patterns produced by v1 of the engine (and by the analyzer, whose nodes
#: are destroyed before they can be tagged if creation half-fails).  Used as a
#: migration net so a first run in an old .toe sweeps the accumulated debris.
LEGACY_NAME_GLOBS = (
    'embryoNode_*',
    'embryo_converge_*',
    'embryo_OUT_*',
    'embryoOut_*',
    f'{STAGE_PREFIX}_*',
    'embryoTempAnalyzer*',
    f'{GEN_PREFIX}_*',
    f'{CONVERGE_PREFIX}_*',
    f'{ANALYZER_NAME}*',
    RENDER_GEO, RENDER_CAM, RENDER_LIGHT, RENDER_TOP,
    MIX_TOP, FIT_TOP, ANIM_TOP, DRIVE_CHOP, FINAL_OUT_NAME,
)

# ---------------------------------------------------------------------------
# Operator taxonomy
# ---------------------------------------------------------------------------

#: Operators TouchDesigner reports as minInputs<=1 but which are only
#: meaningful with two or more sources.  Treated as combiners regardless.
FORCED_COMBINERS = frozenset({
    'compositeTOP', 'crossTOP', 'switchTOP', 'layoutTOP', 'multiplyTOP',
    'subtractTOP', 'addTOP', 'differenceTOP', 'insideTOP', 'outsideTOP',
    'overTOP', 'underTOP', 'screenTOP',
    'mathCHOP', 'mergeCHOP', 'joinCHOP', 'crossCHOP', 'switchCHOP',
    'mergeSOP', 'booleanSOP', 'blendSOP', 'switchSOP', 'railSOP', 'skinSOP',
    'mergePOP', 'switchPOP',
    'mergeDAT', 'joinDAT',
})

#: Operators that genuinely BLEND their inputs into one result, and are
#: therefore safe to build the output convergence tree from.
#:
#: Needing two inputs is not the same as combining them.  A displaceTOP takes
#: two inputs but treats the second as a UV displacement MAP, not as a second
#: picture -- chaining them to merge loose ends warps the image into a uniform
#: field.  Measured: with displaceTOP as the pool's combiner, half of all seeds
#: produced an output where every pixel was identical, and the collapsing node
#: had no mutated parameters at all.  Same trap for remapTOP, lookupTOP and
#: anything else whose second input is a control signal rather than an image.
MERGE_SAFE_COMBINERS = {
    'TOP': frozenset({
        'compositeTOP', 'addTOP', 'multiplyTOP', 'subtractTOP', 'differenceTOP',
        'overTOP', 'underTOP', 'insideTOP', 'outsideTOP', 'screenTOP',
        'maximumTOP', 'minimumTOP', 'crossTOP', 'switchTOP', 'layoutTOP',
    }),
    'CHOP': frozenset({
        'mergeCHOP', 'mathCHOP', 'joinCHOP', 'crossCHOP', 'switchCHOP',
    }),
    'SOP': frozenset({
        # booleanSOP is deliberately NOT here. It takes two inputs, but it is a
        # CSG operation that requires CLOSED MANIFOLD geometry -- handed two
        # arbitrary generated SOPs it reports "Object B is not closed" or a
        # precision error. Same trap as displaceTOP: needing two inputs is not
        # the same as safely blending them. It stays available as a body node.
        'mergeSOP', 'blendSOP', 'switchSOP',
    }),
    'POP': frozenset({'mergePOP', 'switchPOP'}),
    'DAT': frozenset({'mergeDAT', 'joinDAT'}),
}

#: Last-resort source node per family, used only when the GenePool contains no
#: generator for a family that needs one.
FALLBACK_GENERATORS = {
    'TOP': 'noiseTOP',
    'CHOP': 'noiseCHOP',
    'SOP': 'boxSOP',
    'POP': 'boxPOP',
    'DAT': 'textDAT',
    'MAT': 'constantMAT',
}

#: Last-resort combiner per family, used by output convergence.
#:
#: CHOP is mergeCHOP rather than the original engine's mathCHOP, and the reason
#: is NOT that mathCHOP merges badly -- measured, they are identical here.
#: ``mathCHOP.par.chopop`` defaults to 'off', so it passes every channel through
#: and auto-renames collisions exactly as mergeCHOP does, and ``chopop`` is a
#: Menu so metric genes never change it.
#:
#: The difference is how much surface a metric gene can perturb at a point that
#: matters. This node feeds the drive CHOP, which modulates parameters across
#: the whole network. A mergeCHOP exposes NO numeric parameters; a mathCHOP
#: exposes seven (preoff, gain, postoff, fromrange1/2, torange1/2). Randomising
#: those took a clean 0.2-0.6 signal to -52..+16 in a live test -- the zigzag
#: limiter downstream still bounds it, but folding a +/-50 signal through a
#: 2-wide window many times per frame turns smooth motion into hash. The merge
#: stays neutral by construction.
FALLBACK_COMBINERS = {
    'TOP': 'compositeTOP',
    'CHOP': 'mergeCHOP',
    'SOP': 'mergeSOP',
    'POP': 'mergePOP',
    'DAT': 'mergeDAT',
}

#: Terminal marker node per family.
NULL_TYPES = {
    'TOP': 'nullTOP',
    'CHOP': 'nullCHOP',
    'SOP': 'nullSOP',
    'POP': 'nullPOP',
    'DAT': 'nullDAT',
    'MAT': 'nullMAT',
}

#: Families that get a converge + null terminator.  COMPs and MATs are wired
#: through parameters rather than output connectors, so they are left alone.
CONVERGE_FAMILIES = ('TOP', 'CHOP', 'SOP', 'DAT', 'POP')

#: Families tracked up-front by the pool categoriser; unknown ones are added on
#: demand, so this is only a convenience for the common case.
KNOWN_FAMILIES = ('TOP', 'CHOP', 'SOP', 'DAT', 'MAT', 'COMP', 'POP')

# ---------------------------------------------------------------------------
# Cross-family resolution
# ---------------------------------------------------------------------------

#: Families that are GEOMETRY and can be rendered into an image. SOP and POP
#: are peers here: one geometryCOMP happily holds a selectSOP and a selectPOP
#: at once, both flagged for render, and the result is a single lit scene.
GEOMETRY_FAMILIES = ('SOP', 'POP')

#: How a geometry family is pulled into the geometryCOMP.
#: ``family -> (selector operator, the parameter naming its source)``
#: Note the parameter names differ: selectSOP takes ``sops``, selectPOP ``pop``.
GEOMETRY_SELECTORS = {
    'SOP': ('selectSOP', 'sops'),
    'POP': ('selectPOP', 'pop'),
}

#: Direct one-hop conversions INTO a TOP, which is the only family the final
#: output can be. Verified against build 2025.33070 -- and note what is absent:
#: there is no soptoTOP and no dattoTOP, so SOP and DAT cannot reach an image in
#: one step. SOP goes through the renderer; DAT would need DAT->CHOP->TOP.
#: ``family -> (operator, source parameter)``
TO_TOP_CONVERTERS = {
    'CHOP': ('choptoTOP', 'chop'),
    'POP': ('poptoTOP', 'pop'),
}

#: Two-hop routes to a TOP, as ``family -> ((op, par), (op, par))``.
TO_TOP_CHAINS = {
    'DAT': (('dattoCHOP', 'dat'), ('choptoTOP', 'chop')),
}

#: What to do with families that are not TOP.
#:
#: 'separate' leaves them as their own branch -- which is what produced the
#: orphaned POP chain and stranded MATs in the first place.
#:
#: 'render' (default) sends geometry through the renderer and assigns MATs to
#: it. Every visual family then reaches the single output.
#:
#: 'convert' additionally allows gene-chosen conversion straight to TOP where
#: a legal route exists, so a POP can appear as raw point data instead of a lit
#: render, and a CHOP can be drawn as well as drive.
FAMILY_MODE_SEPARATE = 'separate'
FAMILY_MODE_RENDER = 'render'
FAMILY_MODE_CONVERT = 'convert'
DEFAULT_FAMILY_MODE = FAMILY_MODE_RENDER

#: A CHOP is the only thing animating the network, so it stays a driver and is
#: only ALSO drawn when a gene says so -- never instead.
CHOP_DRAW_CHANCE = 0.35

#: Converters that rasterise into a TOP get pinned to the output resolution,
#: otherwise they default to something small and the merge downsamples to it.
CONVERTER_PREFIX = 'embryoConv'

#: Materials are assigned, never converged: a MAT has no output connector at
#: all. One geometryCOMP has exactly ONE material slot, so surplus MATs in the
#: pool stay neutral.
MAT_ASSIGN = True

#: Feed the generated TOP chain into one of the material's texture slots, so
#: the image becomes the SURFACE of the rendered geometry rather than sitting
#: beside it in the composite. This is the last cross-family link available:
#: MATs expose plenty of TOP slots (phongMAT 15, pbrMAT 13, constantMAT and
#: pointspriteMAT 1 each) and NO SOP slots at all -- checked across all 19 MAT
#: types in build 2025.33070, the only SOP-ish parameter anywhere is glslMAT's
#: `targetsop`, which is a deform target and not a texture.
#:
#: Slots are read off the live operator rather than from a table here, so the
#: engine keeps working when Derivative adds or renames maps.
MAT_TEXTURE = True

#: Bridge: when the pool has NO MAT, the engine may insert one so a generated
#: TOP becomes the surface of the rendered geometry. Off until a mutation turns
#: the genome's bridge gene on, then on with probability Bridgechance.
#: ``type -> its colour-map slot`` (verified on 2025.33230): the image goes in
#: the slot that shows it, not in a gene-picked specular or emit map.
BRIDGE_MAT = 'embryoBridgeMat'
BRIDGE_MATERIALS = {
    'phongMAT': 'colormap',
    'pbrMAT': 'basecolormap',
    'constantMAT': 'colormap',
}
DEFAULT_BRIDGE_CHANCE = 0.5

#: Feedback bridge: the TOP chain through a damped loop (see OutputStage._feedback).
FEEDBACK_TOP = 'embryoFeedback'
FEEDBACK_FADE = 'embryoTrailFade'
FEEDBACK_DRIFT = 'embryoTrailDrift'
FEEDBACK_TRAIL = 'embryoTrail'

#: Frames the network runs before the Maxcookms watch judges per-frame cost.
COOK_WATCH_FRAMES = 20

#: Asynchronous Evolve: frames a candidate settles before it is scored, the
#: gap between its two samples when motion counts, and the mean per-pixel
#: change over that gap that scores full motion (1.0).
EVOLVE_SETTLE_FRAMES = 3
EVOLVE_MOTION_GAP = 10
EVOLVE_MOTION_FULL = 0.15
#: Largest Population the population Evolve accepts (each one is a build).
POPULATION_MAX = 32

#: Folder (beside the project) that Bake saves .tox files into.
BAKE_FOLDER = 'baked'

#: Texture slots skipped when picking one.
#:
#: Not because they do not work, but because they need geometry ATTRIBUTES the
#: generated meshes do not carry. Wiring a normalmap onto a mesh with no
#: tangents makes TouchDesigner warn "A MAT is Normal Mapping, but the POP/SOP
#: being used with it ..." -- a real warning about a map that cannot do
#: anything. The remaining slots still give plenty of variety.
MAT_SKIP_SLOTS = frozenset({
    'normalmap',        # needs tangents
    'heightmap',        # needs displacement support on the geometry
    'ambientocclusionmap',
})

#: Bypass any generated operator that is still reporting an error once the
#: network is built.
#:
#: Some operators simply cannot take arbitrary input: booleanSOP is CSG and
#: needs CLOSED MANIFOLD geometry, so wired to two generated SOPs it reports
#: "Object A is not closed" -- measured on 4 of 12 seeds. A blocklist of such
#: operators is the wrong shape, because the next pool brings a different one.
#: Bypassing on the evidence of an actual error generalises, and a bypassed
#: filter passes its input through instead of breaking the chain.
HEAL_ERRORS = True

#: How many healing passes to run. Bypassing one node can clear an error
#: downstream of it, so a second pass is worth it; a third rarely finds more.
HEAL_PASSES = 2

# ---------------------------------------------------------------------------
# Parameter-target wiring (nodes that reference by name, not by wire)
# ---------------------------------------------------------------------------

#: parameter name -> operator family it expects.
TARGET_PARAMS = {
    'top': 'TOP',
    'targettop': 'TOP',
    'chop': 'CHOP',
    'chopnames': 'CHOP',
    'sop': 'SOP',
    'sopnames': 'SOP',
    'dat': 'DAT',
    'dats': 'DAT',
    'mat': 'MAT',
    'cameratarget': 'COMP',
}

#: Feedback nodes must point at an operator downstream of themselves to close
#: the loop, so they bypass the normal target search.
FEEDBACK_TYPES = frozenset({'feedbackTOP', 'feedbackCHOP', 'feedbackSOP'})

# ---------------------------------------------------------------------------
# Metric assignment safety
# ---------------------------------------------------------------------------

#: Parameter pages never touched.  'Common' holds resolution/format/filtering
#: on TOPs -- randomising those is a memory-allocation hazard, not a mutation.
BLOCKED_PAGES = frozenset({'Common'})

#: Exact parameter names (lowercase) never touched.
BLOCKED_PAR_NAMES = frozenset({
    'resolutionw', 'resolutionh', 'resolution', 'outputresolution',
    'aspect', 'aspect1', 'aspect2', 'outputaspect',
    'w', 'h', 'width', 'height', 'depth',
    'format', 'pixelformat', 'npasses', 'passes',
    'cachesize', 'maxsamples', 'timeslice', 'bypass',
    'cookrate', 'rate', 'sourcerate',
    'file', 'reloadpulse', 'active',
})

#: Substrings marking a parameter as a "how many things do we allocate" knob.
#: These are still mutated -- variation in geometry density is the point -- but
#: clamped hard so a seed cannot ask for a two-million-polygon sphere.
COUNT_LIKE_TOKENS = (
    'div', 'rows', 'cols', 'count', 'instance', 'segment',
    'step', 'iteration', 'sample', 'points', 'copies', 'num',
)

#: Inclusive clamp applied to count-like parameters.
COUNT_CLAMP = (1.0, 32.0)

#: Fallback range when a parameter declares no usable normMin/normMax.
DEFAULT_PAR_RANGE = (-1.0, 1.0)

#: Absolute clamp applied to every mutated value, so an unbounded parameter
#: (normMax of 1e9, say) cannot produce a nonsense magnitude.
#:
#: The original Grasshopper Embryo exposed exactly this as a user setting --
#: ``EM_Settings.Interval``, defaulting to (-10, 10), the same numbers. Here it
#: is the ``Metricrange`` parameter, read as a symmetric bound: the clamp is
#: applied to each parameter's own normMin/normMax in both directions, so a
#: single magnitude says everything an interval would.
#:
#: COUNT_CLAMP above is deliberately NOT exposed alongside it. That one is a
#: safety limit on allocation counts, not an aesthetic dial -- widening it lets
#: a seed ask for a sphere with thousands of rows.
DEFAULT_METRIC_RANGE = 10.0

#: How many parameters get mutated per node, inclusive.
PARS_PER_NODE = (1, 3)

#: Fraction of mutated parameters that become CHOP-driven expressions instead
#: of constants.  This is how the CHOP branch reaches the rest of the network:
#: without it the CHOP chain can only influence the single transform at the
#: end, and every other node is frozen at whatever constant its metric gene
#: happened to pick.  Driving parameters scattered across the graph is also
#: what CHOPs are FOR in TouchDesigner.
DEFAULT_CHOP_DRIVE = 0.35

#: How the per-family chain end is decided.
#:
#: 'converge' merges every loose end through a combiner tree -- dense, busy,
#: and every node contributes. It is the original engine's behaviour.
#:
#: 'select' lets an OUTPUT GENE choose one node per family as the result.
#: Nodes that do not feed it become neutral genes: inert now, reachable by a
#: later mutation. That neutral drift is what makes CGP evolvable, and it is
#: what turns Mutate from "reshuffle the whole merge tree" into "change the
#: result a little". Expect sparser images and far more useful mutation.
OUTPUT_MODE_CONVERGE = 'converge'
OUTPUT_MODE_SELECT = 'select'
DEFAULT_OUTPUT_MODE = OUTPUT_MODE_CONVERGE

#: In 'select' mode, destroy the neutral genes instead of keeping them inert.
#: Matches the original Grasshopper Embryo's `RemoveDead` setting. Off by
#: default: seeing the inactive part of the genome is the point, and a mutation
#: can bring any of it back.
DEFAULT_REMOVE_DEAD = False

#: In 'select' mode, skip an output candidate whose image carries no variation
#: at all. Converge mode hides dead branches by mixing a dozen of them; select
#: mode makes one branch THE result, and measured on a filter-heavy pool about
#: one chain in five is visually dead -- edge or emboss of a smooth field,
#: a crushed level, a displace pushed off-image. The output gene still chooses;
#: it just starts from its pick and walks past candidates that are provably
#: blank. Set to 0 to disable and take the gene's first choice regardless.
#:
#: 0.15 measured as the plateau on a filter-heavy pool: mean output range went
#: 0.397 (no check) -> 0.447 (0.01) -> 0.518 (0.06) -> 0.564 (0.15), and 0.30
#: bought nothing further. Some genomes still come out faint, because a single
#: chain of contrast-reducing filters washes out no matter which end you take;
#: converge mode hides that by mixing branches, select mode cannot.
#: Known limit: the check runs during build(), BEFORE metric genes are applied,
#: so it judges default parameters (output selection must precede metrics).
OUTPUT_VIABILITY_MIN = 0.15

#: Points sampled per axis when judging viability. A uniform image is uniform
#: everywhere, so a coarse grid detects it exactly; the only error mode is
#: calling a very sparse image dead, which merely moves on to another candidate.
OUTPUT_VIABILITY_GRID = 5

# ---------------------------------------------------------------------------
# Fitness
# ---------------------------------------------------------------------------

#: Samples per axis when scoring the output. 16 gives 256 samples, which costs
#: a couple of milliseconds -- negligible against the ~100 ms it takes to build
#: the network being scored.
FITNESS_GRID = 16

#: How the CONTENT metrics combine. All inputs are normalised to 0..1.
#:
#: Weighted towards "is there anything here" rather than towards taste. The
#: failure mode of a generative graph is overwhelmingly a flat field, not a bad
#: composition, so contrast and spatial detail carry the most.
FITNESS_WEIGHTS = {
    'contrast': 0.35,
    'detail': 0.30,
    'entropy': 0.20,
    'colour': 0.15,
}

# ---------------------------------------------------------------------------
# Variant browser
# ---------------------------------------------------------------------------

#: Operators of the thumbnail grid. Deliberately NOT tagged as generated:
#: ClearNetwork must leave them alone or the browser would erase itself every
#: time a variant is grown.
#: Base COMP that holds the entire variant browser. Without it the browser's
#: forty-odd operators sit in the same network as the generated genome, which
#: reads as one undifferentiated mesh.
VARIANT_BASE = 'embryoBrowser'

#: inTOP inside that base. A wire cannot cross a COMP boundary, so embryoOut
#: reaches the browser through the base's input connector instead.
VARIANT_IN = 'embryoVarSrc'

VARIANT_PREFIX = 'embryoVar'
VARIANT_FIT = 'embryoVarFit'
VARIANT_GRID = 'embryoVariants'
VARIANT_DAT = 'embryoVarDna'

#: How many variants a Variants pulse grows.
DEFAULT_VARIANT_COUNT = 9

#: Mutation rate for variants. Above zero each is a mutation of the current
#: genome -- "more like this one". At zero they are independent random seeds
#: instead -- "show me something else entirely".
DEFAULT_VARIANT_RATE = 0.35

#: Thumbnail size. Small on purpose: nine of these are alive at once.
VARIANT_THUMB = (320, 180)

#: Number every cell. Without it the grid is unusable in practice -- Pick takes
#: an index, and nothing on screen says which square is index 3.
VARIANT_LABELS = True
VARIANT_LABEL_SIZE = 30

#: Height of the opaque strip the number sits on, ABOVE the thumbnail.
#:
#: Not composited over the image: a compositeTOP SCALES a smaller input up to
#: the output size rather than placing it, so a small corner plate came out
#: filling the whole cell. And a bare glyph over the image is unreadable
#: anyway -- white vanishes on a pale variant, black on a dark one, and the
#: grid always has both. Its own strip is legible against everything.
VARIANT_LABEL_STRIP = 40

#: Default number of hill-climbing steps for Evolve().
DEFAULT_EVOLVE_STEPS = 20

#: Colour applied to inactive (neutral) nodes so they read as switched off.
INACTIVE_COLOR = (0.22, 0.22, 0.26)

#: Vertical gap between the active graph and the neutral genes parked below it.
LAYOUT_DEAD_GAP = 3

#: Cap on how many NODES may be animated, regardless of :data:`DEFAULT_CHOP_DRIVE`.
#: 0 means no cap. Use it to keep motion legible: a network where every node
#: moves reads as noise, while a handful of moving nodes against a still
#: background reads as intent. Which nodes get picked is genome-driven, so the
#: choice is reproducible and changes with the seed.
DEFAULT_MAX_ANIMATED = 0

#: Integer parameters are left as constants even when selected for modulation:
#: a float expression coerced into an int steps in visible jumps, and the
#: parameters most likely to be integers here are counts and modes.
MODULATE_INTS = False

# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

#: Grid step between generated operators.  Must exceed the tile size on both
#: axes or neighbouring tiles touch (nodeX/nodeY is the BOTTOM-LEFT corner).
LAYOUT_COL_WIDTH = 200
LAYOUT_ROW_HEIGHT = 130

#: Uniform tile size for every generated operator.  Mixed tile sizes read as
#: accidental emphasis -- a bigger tile tells the reader it matters more.
LAYOUT_TILE_W = 130
LAYOUT_TILE_H = 90

#: Docked companions (a rampTOP's <name>_keys table, a shader's DATs) are
#: tucked under their host on a short tile. They belong beside the operator
#: they serve -- proximity is a claim about relationship -- and they must fit
#: in the gap between rows or they collide with the row below.
LAYOUT_DOCK_H = 30
LAYOUT_DOCK_GAP = 35

#: Infrastructure (the genome DAT, and by convention the extension DAT, the
#: pulse dispatcher and the GenePool) lives in a column at negative X.
#: Generated operators always occupy x >= 0, so the two can never collide.
LAYOUT_INFRA_X = -200

#: Columns used for the provisional grid during creation.  The final layout is
#: computed from dependency depth once wiring is known.
LAYOUT_COLS = 8

# ---------------------------------------------------------------------------
# Generation defaults (used when the owner COMP exposes no matching parameter)
# ---------------------------------------------------------------------------

DEFAULT_GENEPOOL_COMP = 'GenePool'

# ---------------------------------------------------------------------------
# Saved genomes on disk
# ---------------------------------------------------------------------------

#: Leading part of an auto-generated genome filename. Every Savedna pulse
#: writes a NEW file rather than overwriting one, so a session leaves a library
#: of genomes behind instead of only its last one.
DNA_FILE_PREFIX = 'embryo'

#: Timestamp format inside that filename. Sortable, so the folder listing is
#: chronological without needing a date column.
DNA_FILE_STAMP = '%Y%m%d-%H%M%S'

#: Extensions offered by the load dialog.
DNA_FILE_TYPES = ('json',)

#: Sub-folder used when neither Dnafolder nor Dnafile says where to write.
#: A folder rather than a bare file keeps the library together by default.
DNA_DEFAULT_FOLDER = 'dna'

#: Text DAT inside the owner COMP that holds the expressed genome as JSON.
#: The genome lives in an operator rather than only on the extension instance
#: so it survives a save/reopen and an extension re-init -- and so the user can
#: actually see it.
#:
#: The ``embryo`` prefix is load-bearing, not decoration.  TouchDesigner's
#: import hook resolves a module name against the DATs in scope BEFORE the
#: filesystem, so a DAT called ``dna`` shadows this package's own ``dna``
#: module: ``from .dna import DNA`` inside builder.py then tries to compile the
#: genome JSON as Python and the whole package fails to import.  Never give a
#: DAT the same name as a module.
DNA_DAT_NAME = 'embryoDna'

#: Text DAT holding earlier genomes (JSON list, newest last) for Back.
HISTORY_DAT = 'embryoHistory'
HISTORY_SIZE = 20
DEFAULT_NODE_COUNT = 24
DEFAULT_OPTIONAL_INPUT_CHANCE = 0.75

#: How far back a node may reach for its inputs, counted in cells of the SAME
#: family.  0 means "all the way back", which is what CGP calls unrestricted
#: levels-back and is the source of a severe positional bias: node 0 is a
#: candidate for every later node while the last node is a candidate for none.
#: Measured over 20 runs of a 24-cell genome with no limit, index 0 had a
#: fan-out of 79 while indices 22 and 23 had a fan-out of 0 and fed nothing in
#: 20 runs out of 20 -- the tail of the genome was decorative.  A window makes
#: participation roughly uniform and, because a node can no longer short-circuit
#: back to the first cell, it also makes the graphs markedly deeper.
DEFAULT_LEVELS_BACK = 4
DEFAULT_ASSIGN_METRICS = True
DEFAULT_DEBUG = True

#: Parameters forced on after creation so a generated chain is actually alive.
#: A noiseCHOP without timeslice outputs a constant -- the CHOP branch would
#: drive nothing and the result would sit frozen.
LIVE_PARS = {
    'noiseCHOP': {'timeslice': True},
    'lfoCHOP': {'timeslice': True},
}

#: How much empty space to leave around the framed geometry (1.0 = exactly fits).
RENDER_FRAME_MARGIN = 1.6

#: Resolution of the final output, and of the renderTOP feeding it.
#: This has to be pinned somewhere: a compositeTOP left on 'useinput' adopts
#: the SMALLER input, so a 1280x720 render composited over a 256x256 generated
#: TOP chain silently comes out at 256x256.
OUTPUT_RESOLUTION = (1280, 720)

#: Used when no GenePool COMP exists and no pool is passed in.
DEFAULT_OP_POOL = (
    'noiseTOP', 'blurTOP', 'levelTOP', 'transformTOP', 'compositeTOP',
    'noiseCHOP', 'mathCHOP', 'limitCHOP', 'lagCHOP', 'patternCHOP',
    'noiseSOP', 'transformSOP', 'boxSOP', 'sphereSOP',
)
