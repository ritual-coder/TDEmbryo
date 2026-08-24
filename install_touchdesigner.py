"""One-shot installer for the Embryo COMP inside a TouchDesigner project.

Run it from TD's textport::

    import sys; sys.path.insert(0, '/path/to/TDEmbryo')
    import install_touchdesigner as inst
    inst.install()

or paste the file into a Text DAT and call ``op('installer').module.install()``.

It is idempotent: run it again after editing the package and it repairs the
COMP in place rather than duplicating anything. An existing GenePool with
operators in it is left alone -- pass ``reset_pool=True`` to restore the
built-in vocabulary.
"""

import sys
from pathlib import Path

# TouchDesigner injects `op`, `baseCOMP` and friends into code it evaluates
# itself -- the textport, a Text DAT, an extension. A module reached by a plain
# `import` gets none of them, so the obvious install route died on
# `NameError: name 'op' is not defined` at the very first line of install().
# Pull them off the td module when they are not already in scope.
try:                                    # pragma: no cover - TD-namespace path
    op                                  # noqa: F821
except NameError:                       # pragma: no cover - imported-module path
    from td import (                    # noqa: F401
        op, baseCOMP, textDAT, parameterexecuteDAT,
    )
import td                               # noqa: E402,F401

#: Folder CONTAINING the `embryo` package. Adjust if you move things.
try:
    # The installer sits NEXT TO the `embryo` package, so its own folder is the
    # right answer on every machine. A hardcoded path shipped the author's
    # home directory to everyone who cloned the repo, and their Embryopath
    # came out pointing at a folder that does not exist.
    PACKAGE_ROOT = str(Path(__file__).resolve().parent)
except NameError:            # pasted into a Text DAT -- no __file__ to go on
    PACKAGE_ROOT = ''.join(project.folder) if 'project' in dir() else ''  # noqa: F821

TILE_W, TILE_H = 130, 90
STEP_X, STEP_Y = 200, 130
INFRA_X = -200

#: The starting vocabulary: every family gets generators, filters and a
#: combiner, so the engine never has to fall back to a hardcoded operator.
VOCABULARY = [
    ('noiseTOP', 0), ('rampTOP', 0), ('blurTOP', 0), ('levelTOP', 0),
    ('transformTOP', 0), ('edgeTOP', 0), ('hsvadjustTOP', 0),
    ('compositeTOP', 1), ('crossTOP', 1),
    ('noiseCHOP', 2), ('lfoCHOP', 2), ('lagCHOP', 2), ('limitCHOP', 2), ('mathCHOP', 2),
    ('boxSOP', 3), ('sphereSOP', 3), ('gridSOP', 3), ('noiseSOP', 3),
    ('transformSOP', 3), ('mergeSOP', 3),
]


def install(parent_path='/project1', name='embryo', package_root=PACKAGE_ROOT,
            reset_pool=False):
    """Create (or repair) the Embryo COMP. Returns the COMP.

    Safe to re-run: existing parameters keep their values and a GenePool that
    already has operators in it is LEFT ALONE. Pass ``reset_pool=True`` to
    throw a customised palette away and restore the built-in vocabulary.
    """
    root = op(parent_path)                                   # noqa: F821
    if root is None:
        raise ValueError(f'No such COMP: {parent_path}')

    comp = root.op(name) or root.create(baseCOMP, name)      # noqa: F821
    comp.nodeX, comp.nodeY = 0, 0
    comp.nodeWidth, comp.nodeHeight = TILE_W, TILE_H
    comp.viewer, comp.activeViewer = True, False
    comp.par.parentshortcut = name
    comp.color = (0.36, 0.62, 0.45)          # the entry point, and the only colour

    _pars(comp, package_root)
    _gene_pool(comp, reset_pool)
    _bridge(comp, package_root)
    _dispatcher(comp)
    _docs(comp)

    comp.par.ext0object = "op('./EmbryoExt').module.EmbryoEngine(me)"
    comp.par.ext0name = 'Embryo'
    comp.par.ext0promote = True
    comp.par.initextonstart = True
    comp.par.reinitextensions.pulse()
    comp.par.opviewer = './embryoOut'        # the face is the deliverable

    print(f'Embryo installed at {comp.path}. Pulse "Generate" to grow a network.')
    return comp


def _page(comp, title):
    for page in comp.customPages:
        if page.name == title:
            return page
    return comp.appendCustomPage(title)


def _pars(comp, package_root):
    have = {p.name for p in comp.customPars}

    def add(page, kind, nm, help_text, default=None, lo=None, hi=None):
        if nm in have:
            return None
        par = getattr(page, 'append' + kind)(nm)[0]
        if lo is not None:
            par.normMin, par.normMax = lo, hi
        if default is not None:
            par.default = default
            par.val = default
        par.help = help_text
        return par

    main = _page(comp, 'Embryo')
    add(main, 'Int', 'Seed', 'Master seed. One integer determines the whole network.', 42, 0, 9999)
    add(main, 'Int', 'Nodecount', 'How many genome cells to grow.', 24, 1, 120)
    add(main, 'Float', 'Optionalinputs',
        'Chance a zero-input filter still gets wired. Higher = deeper chains.', 0.75, 0.0, 1.0)
    add(main, 'Float', 'Chopdrive',
        'Share of mutated parameters driven by the CHOP chain instead of held '
        'constant. This is how CHOPs reach the whole network.', 0.35, 0.0, 1.0)
    add(main, 'Int', 'Maxanimated',
        'Cap on how many nodes may be animated by the CHOP chain. 0 = no cap.',
        0, 0, 60)
    outp = add(main, 'Menu', 'Outputmode',
               "How the result is chosen. 'converge' merges every loose end. "
               "'select' lets an output gene pick one node per family and "
               "leaves the rest as neutral genes a mutation can reactivate.")
    if outp is not None:
        outp.menuNames = ['converge', 'select']
        outp.menuLabels = ['Converge everything', 'Output gene selects']
        outp.default = 'converge'
        outp.val = 'converge'
    fam = add(main, 'Menu', 'Familymode',
              "How non-TOP families reach the single output. 'render' sends "
              "geometry (SOP+POP) through the renderer and assigns MATs to it. "
              "'convert' also allows gene-chosen conversion straight to a TOP. "
              "'separate' leaves them as unconnected branches.")
    if fam is not None:
        fam.menuNames = ['render', 'convert', 'separate']
        fam.menuLabels = ['Render geometry', 'Render + convert', 'Leave separate']
        fam.default = 'render'
        fam.val = 'render'
    add(main, 'Toggle', 'Removedead',
        'In select mode, delete the neutral genes instead of leaving them '
        'inert. Off keeps them visible and reachable by mutation.', False)
    add(main, 'Int', 'Levelsback',
        'How far back a node may reach for inputs (CGP levels-back). '
        '0 = unlimited, which starves the tail of the genome.', 4, 0, 24)
    add(main, 'Toggle', 'Assignmetrics', 'Apply metric genes to operator parameters.', True)
    add(main, 'Float', 'Metricrange',
        'Symmetric bound on mutated parameter values -- the original engine '
        'exposed exactly this as Interval(-10, 10). Allocation counts keep '
        'their own hard limit regardless.', 10.0, 0.1, 50.0)
    add(main, 'Toggle', 'Debug', 'Print build progress to the textport.', True)
    add(main, 'Str', 'Genepool', 'Child COMP whose children define the vocabulary.', 'GenePool')

    actions = _page(comp, 'Actions')
    for nm, txt in [('Generate', 'Grow a new network from Seed.'),
                    ('Randomseed', 'Roll a new master seed and grow it.'),
                    ('Regenerate', 'Rebuild the current genome (use after editing GenePool).'),
                    ('Mutate', 'Perturb the current genome by Mutaterate and rebuild.'),
                    ('Clearnet', 'Destroy every generated operator.'),
                    ('Variants', 'Grow several variants into the thumbnail grid.'),
                    ('Pickvariant', 'Keep the variant named by Pick.')]:
        add(actions, 'Pulse', nm, txt)
    add(actions, 'Float', 'Mutaterate', 'Per-gene mutation probability.', 0.15, 0.0, 1.0)
    add(actions, 'Pulse', 'Evolve',
        'Hill climb: mutate, score the output, keep the improvements. Use '
        'converge with Mutaterate around 0.1, or select with 0.3-0.5 -- '
        'select mutations are mostly neutral, so a low rate barely moves it.')
    add(actions, 'Int', 'Evolvesteps', 'How many hill-climbing steps Evolve takes.',
        20, 1, 200)
    add(actions, 'Int', 'Variantcount', 'How many variants the grid shows.', 9, 1, 25)
    add(actions, 'Float', 'Variantrate',
        'Mutation rate for variants. Above zero each is a mutation of the '
        'current genome; at zero they are independent random seeds.', 0.35, 0.0, 1.0)
    add(actions, 'Int', 'Pick', 'Which variant Pickvariant keeps.', 0, 0, 24)

    setup = _page(comp, 'Setup')
    path_par = add(setup, 'Folder', 'Embryopath',
                   'Folder CONTAINING the embryo package. Empty = project.folder.')
    if path_par is not None:
        path_par.val = package_root
    add(setup, 'Folder', 'Dnafolder',
        'Folder the genome library is saved into. Every Save DNA writes a NEW '
        'file here, named for the time and the genome. Empty = a "dna" folder '
        'beside the project.')
    add(setup, 'File', 'Dnafile',
        'The genome file last saved or loaded. Set for you; Load DNA opens a '
        'browser rather than reading this.')
    for nm, txt in [('Savedna', 'Write the current genome into Dnafolder as a new JSON file.'),
                    ('Loaddna', 'Browse for a saved genome and express it.'),
                    ('Reloadcode', 'Re-import the embryo package after editing it on disk.')]:
        add(setup, 'Pulse', nm, txt)


def _gene_pool(comp, reset=False):
    existing = comp.op('GenePool')
    pool = existing or comp.create(baseCOMP, 'GenePool')              # noqa: F821
    pool.nodeX, pool.nodeY = INFRA_X, 0
    pool.nodeWidth, pool.nodeHeight = TILE_W, TILE_H
    pool.viewer, pool.activeViewer = True, False
    pool.comment = 'Palette: types only, never cooks. Drop ops in to extend the vocabulary.'

    pool.allowCooking = False       # before any child exists, so none ever cooks

    # A pool with operators in it is the USER'S vocabulary, curated by hand and
    # not reconstructible from this file. Re-running the installer to pick up a
    # new parameter must not throw it away -- that is a one-keystroke loss of
    # the most personal thing in the project.
    if existing is not None and list(pool.children) and not reset:
        return pool

    for child in list(pool.children):
        # Destroying an operator takes its docked companions with it (a rampTOP
        # carries a <name>_keys table), so a child collected a moment ago may
        # already be gone. That is the cascade working, not an error.
        try:
            if child.valid:
                child.destroy()
        except Exception:
            continue

    columns = {}
    for op_type, row in VOCABULARY:
        col = columns.get(row, 0)
        columns[row] = col + 1
        node = pool.create(getattr(td, op_type), op_type)             # noqa: F821
        node.nodeX, node.nodeY = col * STEP_X, -row * STEP_Y
        node.nodeWidth, node.nodeHeight = TILE_W, TILE_H
        node.viewer, node.activeViewer = True, False

    # The palette is deliberately NOT wired. Its operators exist to name TYPES;
    # the engine scans the children's OPType and ignores wiring completely.
    #
    # The catch is cook errors: an unwired filter reports "Not enough sources
    # specified" the first time it cooks, and TouchDesigner CACHES that -- once
    # it has happened, switching cooking off will not clear it, which is why an
    # earlier version of this installer wired everything up just to keep the
    # pool from going red. Setting allowCooking=False BEFORE the children exist
    # avoids the problem entirely: they never cook, so they never error.
    #
    # (To clean up a pool that already went red without recreating it: turn
    # cooking off first, THEN remove the wires. The operators keep the clean
    # state from their last good cook.)
    pool.allowCooking = False

    return pool


def _bridge(comp, package_root):
    dat = comp.op('EmbryoExt') or comp.create(textDAT, 'EmbryoExt')   # noqa: F821
    dat.par.language = 'python'
    source = Path(package_root) / 'EmbryoExt.py'
    if not source.exists():
        # Leaving the DAT empty here means ext0object evaluates against nothing
        # and the extension silently never loads -- the COMP looks installed
        # and every pulse does nothing. Say so instead.
        raise FileNotFoundError(
            f'EmbryoExt.py not found at {source}. Pass the folder that '
            f'contains both EmbryoExt.py and the embryo package, e.g. '
            f'install(package_root="/path/to/TDEmbryo").')
    dat.text = source.read_text(encoding='utf-8')
    dat.nodeX, dat.nodeY = INFRA_X, -STEP_Y
    dat.nodeWidth, dat.nodeHeight = TILE_W, TILE_H
    dat.viewer, dat.activeViewer = True, False
    return dat


def _dispatcher(comp):
    dat = comp.op('parexec') or comp.create(parameterexecuteDAT, 'parexec')   # noqa: F821
    dat.nodeX, dat.nodeY = INFRA_X, -2 * STEP_Y
    dat.nodeWidth, dat.nodeHeight = TILE_W, TILE_H
    dat.viewer, dat.activeViewer = True, False
    dat.par.op = comp
    dat.par.pars = ('Generate Randomseed Regenerate Mutate Clearnet Evolve '
                    'Variants Pickvariant Savedna Loaddna Reloadcode')
    dat.par.onpulse = True

    body = '''\tcomp = par.owner
\tengine = comp.ext.Embryo

\tif par.name == 'Generate':
\t\tengine.GenerateNetwork()
\telif par.name == 'Randomseed':
\t\tengine.RandomSeed()
\telif par.name == 'Regenerate':
\t\tengine.Regenerate()
\telif par.name == 'Mutate':
\t\tengine.Mutate(comp.par.Mutaterate.eval())
\telif par.name == 'Clearnet':
\t\tengine.ClearNetwork()
\telif par.name == 'Evolve':
\t\tengine.Evolve()
\telif par.name == 'Variants':
\t\tengine.Variants()
\telif par.name == 'Pickvariant':
\t\tengine.PickVariant()
\telif par.name == 'Savedna':
\t\tengine.SaveDNA()
\telif par.name == 'Loaddna':
\t\tengine.LoadDNAInteractive()
\telif par.name == 'Reloadcode':
\t\tcomp.op('EmbryoExt').module.Reload()
\treturn'''
    marker = '\t\tpar: The Par object that was pulsed\n\t"""\n'
    text = dat.text
    if marker in text and 'engine = comp.ext.Embryo' not in text:
        head, _, tail = text.partition(marker)
        # Replace only the stub body of onPulse, leaving every other callback
        # signature in the template untouched.
        stub_end = tail.index('\n\n') if '\n\n' in tail else len(tail)
        dat.text = head + marker + body + tail[stub_end:]
    return dat


def _docs(comp):
    dat = comp.op('agents_md') or comp.create(textDAT, 'agents_md')   # noqa: F821
    dat.par.language = 'text'
    dat.nodeX, dat.nodeY = INFRA_X, -4 * STEP_Y
    dat.nodeWidth, dat.nodeHeight = TILE_W, TILE_H
    dat.viewer, dat.activeViewer = True, False
    if not (dat.text or '').strip():
        dat.text = ('# Embryo\n\nSee embryo/README.md next to the project for the '
                    'full description; this COMP grows a CGP network into one output '
                    'at embryoOut.\n')
    return dat


if __name__ == '__main__':
    install()
