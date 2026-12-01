"""The population Evolve's breeding step, which runs without TouchDesigner."""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from embryo.dna import DNA, next_generation  # noqa: E402


def genes(d):
    return d.function_genes + d.topology_genes + d.metric_genes


class NextGenerationTests(unittest.TestCase):

    def setUp(self):
        self.pop = [DNA.from_seed(s, 12) for s in range(6)]
        self.scores = [0.1, 0.9, 0.3, 0.2, 0.5, 0.4]

    def test_best_survives_unchanged_with_its_score(self):
        kids, scores = next_generation(self.pop, self.scores, 0.2, random.Random(1))
        self.assertEqual(genes(kids[0]), genes(self.pop[1]))
        self.assertEqual(scores, [0.9, None, None, None, None, None])

    def test_children_are_new_genomes_mixing_parents(self):
        kids, _ = next_generation(self.pop, self.scores, 0.0, random.Random(2))
        self.assertEqual(len(kids), len(self.pop))
        parents = [genes(p) for p in self.pop]
        for kid in kids[1:]:
            g = genes(kid)
            # rate 0: every gene comes from some parent at the same position
            self.assertTrue(all(any(p[i] == v for p in parents) for i, v in enumerate(g)))

    def test_tournaments_favour_better_parents(self):
        # Over many draws the worst genome (score 0.1) must father fewer children
        # than the best -- otherwise selection is just noise.
        worst, best = genes(self.pop[0]), genes(self.pop[1])
        from_worst = from_best = 0
        rng = random.Random(3)
        for _ in range(200):
            kids, _ = next_generation(self.pop, self.scores, 0.0, rng)
            for kid in kids[1:]:
                g = genes(kid)
                from_worst += sum(a == b for a, b in zip(g, worst))
                from_best += sum(a == b for a, b in zip(g, best))
        self.assertGreater(from_best, 2 * from_worst)


if __name__ == '__main__':
    unittest.main()
