"""GenePool reading, with fake operators: what becomes a gene and under which name.

A genome indexes the pool, so these rules decide whether a saved genome still
builds the same network.
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.modules.setdefault('td', types.ModuleType('td'))   # genepool imports td; unused here

from embryo.genepool import GenePool, comp_gene_key, comp_gene_spec  # noqa: E402
from embryo.log import Log  # noqa: E402


class FakeOp:
    def __init__(self, name, op_type, family, children=(), bypass=False):
        self.name, self.OPType, self.family = name, op_type, family
        self.children, self.bypass = list(children), bypass
        self.isCOMP = family == 'COMP'
        self.dock = None


class FakePool(FakeOp):
    def findChildren(self, depth=1):
        return self.children


class FakeOwner:
    def __init__(self, pool):
        self.name, self.pool = 'embryo', pool

    def op(self, name):
        return self.pool if name == self.pool.name else None


def tool(name='glitch', ins=1):
    parts = [FakeOp(f'in{i}', 'inTOP', 'TOP') for i in range(ins)]
    return FakeOp(name, 'baseCOMP', 'COMP', parts + [FakeOp('out1', 'outTOP', 'TOP')])


class CompGeneTests(unittest.TestCase):

    def test_comp_with_out_operator_is_a_gene(self):
        comp = tool(ins=2)
        self.assertEqual(comp_gene_key(comp), 'comp:glitch')
        spec = comp_gene_spec(comp, 'comp:glitch')
        self.assertEqual((spec.family, spec.min_inputs, spec.max_inputs), ('TOP', 2, 2))

    def test_comp_without_out_operator_keeps_its_type(self):
        # A camera or an empty base built as before, so old genomes still match.
        self.assertIsNone(comp_gene_key(FakeOp('cam1', 'cameraCOMP', 'COMP')))
        self.assertIsNone(comp_gene_key(FakeOp('noise1', 'noiseTOP', 'TOP')))

    def test_operators_that_only_start_with_in_or_out_are_not_ports(self):
        # infoCHOP / inverseCurveSOP start with 'in' but are not inputs.
        comp = FakeOp('probe', 'baseCOMP', 'COMP', [
            FakeOp('info1', 'infoCHOP', 'CHOP'), FakeOp('out1', 'outCHOP', 'CHOP')])
        spec = comp_gene_spec(comp, 'comp:probe')
        self.assertEqual((spec.family, spec.max_inputs), ('CHOP', 0))

    def test_in_operators_of_another_family_are_not_inputs(self):
        comp = tool(ins=1)
        comp.children.append(FakeOp('in2', 'inCHOP', 'CHOP'))
        self.assertEqual(comp_gene_spec(comp, 'comp:glitch').max_inputs, 1)


class PoolReadingTests(unittest.TestCase):

    def test_bypassed_operator_leaves_the_vocabulary(self):
        pool = FakePool('GenePool', 'baseCOMP', 'COMP', [
            FakeOp('noise1', 'noiseTOP', 'TOP'),
            FakeOp('blur1', 'blurTOP', 'TOP', bypass=True),
            tool()])
        gp = GenePool(Log())
        self.assertTrue(gp.load_from_comp(FakeOwner(pool), 'GenePool'))
        self.assertEqual(gp.op_types, ['noiseTOP', 'comp:glitch'])


if __name__ == '__main__':
    unittest.main()
