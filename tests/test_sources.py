"""Sources (your own operators) are always within reach of their family's cells."""

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.modules.setdefault('td', types.ModuleType('td'))   # builder imports td; unused here

from embryo.builder import GraphBuilder  # noqa: E402


def cell(index, family='SOP'):
    return SimpleNamespace(index=index, family=family, alive=True, topology_gene=12345)


class SourceDrawTests(unittest.TestCase):

    def draw(self, candidates, inputs, levels_back=4):
        me = SimpleNamespace(levels_back=levels_back, inputs=inputs)
        return GraphBuilder._draw_source(me, cell(5), candidates, 0, set())

    def test_first_cell_of_a_family_can_take_a_source(self):
        # No earlier SOP cell: the Source is the only choice, and must be taken.
        source = cell(-1)
        self.assertIs(self.draw([], [source]), source)

    def test_source_of_another_family_is_not_offered(self):
        self.assertIsNone(self.draw([], [cell(-1, family='TOP')]))

    def test_source_stays_reachable_past_levels_back(self):
        source = cell(-1)
        earlier = [cell(i) for i in range(10)]
        picks = set()
        for gene in range(200):
            me = SimpleNamespace(levels_back=2, inputs=[source])
            c = cell(11)
            c.topology_gene = gene
            picks.add(GraphBuilder._draw_source(me, c, earlier, 0, set()).index)
        self.assertIn(-1, picks)
        self.assertTrue(picks <= {-1, 8, 9})


if __name__ == '__main__':
    unittest.main()
