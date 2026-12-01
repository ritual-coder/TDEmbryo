"""Embryo -- Cartesian Genetic Programming for TouchDesigner.

A genome is three arrays of integers and floats.  Expressing it builds a real
TouchDesigner network: operators chosen by function genes, wired by topology
genes, tuned by metric genes.  Mutate the genome and the network changes with
it; cross two genomes and you get a network that inherits from both.

Typical use, from the extension on a Base COMP::

    op('embryo').Embryo.GenerateNetwork(seed=42, node_count=24)
    op('embryo').Embryo.Mutate(0.15)
    op('embryo').Embryo.SaveDNA('good_one.json')

Or headless, without TouchDesigner, to breed genomes offline::

    from embryo.dna import DNA
    child = DNA.from_seed(1, 24).crossover(DNA.from_seed(2, 24))
"""

from __future__ import annotations

__version__ = '3.0.0'

__all__ = [
    'EmbryoEngine', 'DNA', 'GenePool', 'GraphBuilder', 'MetricAssigner',
    'Log', 'config', 'reload_all', '__version__',
]


def __getattr__(name: str):
    """Import submodules lazily.

    ``embryo.dna`` is pure Python and must stay importable outside
    TouchDesigner; everything else needs the ``td`` module.  Deferring the
    imports means ``from embryo.dna import DNA`` works in a plain interpreter
    even though ``embryo.engine`` could never load there.
    """
    if name == 'DNA':
        from .dna import DNA
        return DNA
    if name == 'EmbryoEngine':
        from .engine import EmbryoEngine
        return EmbryoEngine
    if name == 'GenePool':
        from .genepool import GenePool
        return GenePool
    if name == 'GraphBuilder':
        from .builder import GraphBuilder
        return GraphBuilder
    if name == 'MetricAssigner':
        from .metrics import MetricAssigner
        return MetricAssigner
    if name == 'Log':
        from .log import Log
        return Log
    if name == 'config':
        # import_module, not `from . import config`: the attribute name matches
        # the submodule name, so the plain form would re-enter this function.
        import importlib
        return importlib.import_module('.config', __name__)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


#: Every submodule, each after the modules it imports. See reload_all().
RELOAD_ORDER = ('config', 'log', 'dna', 'fitness', 'genepool', 'metrics',
                'output', 'builder', 'variants', 'engine')   # output imports metrics


def reload_all() -> None:
    """Re-import every Embryo module after editing the source on disk.

    Reloads each submodule IN PLACE, in dependency order, rather than dropping
    them from ``sys.modules``.  The difference matters: dropping a module and
    letting it be re-imported creates a NEW module object, while every module
    that already did ``from . import config`` keeps pointing at the OLD one --
    so ``engine`` carries on reading a stale config and new settings appear to
    have no effect (observed as ``AttributeError: module 'embryo.config' has no
    attribute ...`` from code that plainly references it).  ``importlib.reload``
    mutates the existing object, so those references see the new values.

    The caller still has to re-bind any name it imported FROM these modules --
    the Text DAT bridge does that in its own ``Reload()`` before pulsing
    ``reinitextensions``.
    """
    import importlib
    import sys

    # Dependency order: a module is reloaded only after everything it imports.
    #
    # EVERY submodule has to be listed. `variants` and `fitness` were missing,
    # and the omission is silent in the worst way: Reload() reports success,
    # the file on disk is correct, `inspect.getsource` (which reads the FILE)
    # shows the new code -- and the loaded bytecode is still the old one. The
    # test suite asserts this tuple covers the package so a new module cannot
    # be forgotten the same way (tests/test_dna.py).
    for name in RELOAD_ORDER:
        module = sys.modules.get(f'{__name__}.{name}')
        if module is not None:
            importlib.reload(module)

    from .genepool import clear_spec_cache
    clear_spec_cache()
    importlib.reload(sys.modules[__name__])
