"""Tests for the parts of Embryo that run without TouchDesigner.

    python -m unittest discover -s tests
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import embryo  # noqa: E402
from embryo.dna import DNA, OUTPUT_GENE_COUNT, ROUTE_GENE_COUNT  # noqa: E402


class DNATests(unittest.TestCase):

    def test_same_seed_same_genome(self):
        # The README's core promise: one integer reproduces the network.
        self.assertEqual(DNA.from_seed(42, 24).to_dict(), DNA.from_seed(42, 24).to_dict())
        self.assertNotEqual(DNA.from_seed(42, 24).to_dict(), DNA.from_seed(43, 24).to_dict())

    def test_json_round_trip(self):
        dna = DNA.from_seed(7, 24).mutate(0.5, seed=1)
        self.assertEqual(DNA.from_json(dna.to_json()).to_dict(), dna.to_dict())

    def test_mutate_leaves_parent_untouched(self):
        parent = DNA.from_seed(7, 24)
        before = parent.to_dict()
        child = parent.mutate(1.0, seed=3)
        self.assertEqual(parent.to_dict(), before)
        self.assertNotEqual(child.to_dict(), before)
        child.validate()

    def test_crossover_takes_every_gene_from_a_parent(self):
        # Breed's core: each child gene is one parent's gene at the same index.
        a, b = DNA.from_seed(1, 24), DNA.from_seed(2, 30)
        a_before, b_before = a.to_dict(), b.to_dict()
        child = a.crossover(b, seed=5)
        self.assertEqual(len(child), 24)                 # shorter parent wins
        for name in ('function_genes', 'topology_genes', 'metric_genes'):
            mine, theirs, got = getattr(a, name), getattr(b, name), getattr(child, name)
            self.assertTrue(all(g in (mine[i], theirs[i]) for i, g in enumerate(got)), name)
        self.assertNotEqual(child.function_genes, a.function_genes)   # mixed, not a copy
        self.assertNotEqual(child.function_genes, b.function_genes[:24])
        self.assertEqual((a.to_dict(), b.to_dict()), (a_before, b_before))
        child.validate()

    def test_short_gene_lists_still_load(self):
        data = DNA.from_seed(7, 24).to_dict()
        data['output_genes'] = data['output_genes'][:3]
        data['route_genes'] = data['route_genes'][:3]
        dna = DNA.from_dict(data)
        self.assertEqual(len(dna.output_genes), OUTPUT_GENE_COUNT)
        self.assertEqual(len(dna.route_genes), ROUTE_GENE_COUNT)

    def test_old_format_without_output_or_route_genes_loads(self):
        data = DNA.from_seed(7, 24).to_dict()
        del data['output_genes'], data['route_genes']
        data['format'] = 2
        DNA.from_dict(data)


def _v2_fingerprint(dna):
    """Hash of every gene that existed before bridges (format 4)."""
    import hashlib, json
    data = {k: v for k, v in dna.to_dict().items() if k not in ('bridge_genes', 'format', 'pool', 'types')}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


class BridgeTests(unittest.TestCase):
    """Bridges must not change a single pre-existing gene ("keep the exact look")."""

    # Recorded from the v2 code before bridge genes existed.
    V2_SEED = '5f80b5370c387d0b'
    V2_MUTATE = '4e4eb81b8e10c12e'
    V2_CROSS = '59e5d234bfa78e3a'

    def test_seed_mutate_crossover_keep_every_v2_gene(self):
        a = DNA.from_seed(42, 24)
        self.assertEqual(_v2_fingerprint(a), self.V2_SEED)
        self.assertEqual(_v2_fingerprint(a.mutate(0.3, seed=7)), self.V2_MUTATE)
        self.assertEqual(_v2_fingerprint(a.crossover(DNA.from_seed(7, 24), seed=5)), self.V2_CROSS)

    def test_bridges_start_off_and_only_mutation_turns_them_on(self):
        from embryo.dna import BRIDGE_GENE_COUNT
        a = DNA.from_seed(42, 24)
        self.assertEqual(a.bridge_genes, [0] * BRIDGE_GENE_COUNT)
        old = a.to_dict(); del old['bridge_genes']; old['format'] = 4
        self.assertEqual(DNA.from_dict(old).bridge_genes, [0] * BRIDGE_GENE_COUNT)
        on = a.mutate(1.0, seed=3)
        self.assertTrue(all(g > 0 for g in on.bridge_genes))
        self.assertEqual(DNA.from_json(on.to_json()).bridge_genes, on.bridge_genes)
        held = a.mutate(1.0, seed=3, mutate_outputs=False)
        self.assertEqual(held.bridge_genes, [0] * BRIDGE_GENE_COUNT)


class PoolFingerprintTests(unittest.TestCase):

    def test_pool_fingerprint_survives_save_mutate_and_matching_crossover(self):
        a = DNA.from_seed(1, 24); a.pool = {'id': 'abc', 'genes': 20}
        self.assertEqual(DNA.from_json(a.to_json()).pool, a.pool)
        self.assertEqual(a.mutate(0.5, seed=1).pool, a.pool)
        b = DNA.from_seed(2, 24); b.pool = dict(a.pool)
        self.assertEqual(a.crossover(b, seed=1).pool, a.pool)
        b.pool = {'id': 'other', 'genes': 20}
        self.assertIsNone(a.crossover(b, seed=1).pool)       # mixed parents: unknown
        old = a.to_dict(); del old['pool']
        self.assertIsNone(DNA.from_dict(old).pool)            # older files have none

    def test_same_genes_ignores_provenance(self):
        a = DNA.from_seed(1, 24)
        b = DNA.from_dict(a.to_dict()); b.pool = {'id': 'x', 'genes': 1}; b.lineage = {}
        self.assertTrue(a.same_genes(b))
        self.assertFalse(a.same_genes(a.mutate(1.0, seed=2)))


class TypeRecordTests(unittest.TestCase):

    def test_types_survive_save_and_copy_but_not_new_genes(self):
        a = DNA.from_seed(1, 24); a.types = ['noiseTOP'] * 24
        self.assertEqual(DNA.from_json(a.to_json()).types, a.types)
        self.assertEqual(a.copy().types, a.types)
        self.assertIsNone(a.mutate(0.2, seed=1).types)        # genes changed: stale
        self.assertIsNone(a.crossover(DNA.from_seed(2, 24), seed=1).types)
        self.assertIsNone(a.resize(30, seed=1).types)


class PackageTests(unittest.TestCase):

    def test_reload_order_covers_every_module(self):
        # A module missing here keeps running stale bytecode after Reloadcode.
        on_disk = {p.stem for p in (ROOT / 'embryo').glob('*.py') if p.stem != '__init__'}
        self.assertEqual(set(embryo.RELOAD_ORDER), on_disk)

    def test_reload_order_puts_each_module_after_what_it_imports(self):
        # A module reloaded before one it imports from keeps the OLD functions.
        import re
        order = list(embryo.RELOAD_ORDER)
        for name in order:
            text = (ROOT / 'embryo' / f'{name}.py').read_text(encoding='utf-8')
            for dep in re.findall(r'^from \.(\w+) import', text, re.M):
                self.assertLess(order.index(dep), order.index(name), f'{name} imports {dep}')


if __name__ == '__main__':
    unittest.main()
