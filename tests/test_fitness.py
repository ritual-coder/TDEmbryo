"""Fitness maths, with a fake TOP -- the only thing Fitness needs is sample()."""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from embryo.fitness import Fitness  # noqa: E402
from embryo.log import Log  # noqa: E402


class FakeTOP:
    width, height = 64, 64

    def __init__(self, pixel):
        self.pixel = pixel

    def sample(self, x, y):
        return self.pixel(x, y)


class FitnessTests(unittest.TestCase):

    def setUp(self):
        self.fitness = Fitness(Log(enabled=False))

    def test_flat_grey_scores_zero(self):
        # Well exposed but empty: exposure multiplies content, so nothing to show = 0.
        self.assertEqual(self.fitness.measure(FakeTOP(lambda x, y: (0.5, 0.5, 0.5, 1)))['score'], 0.0)

    def test_noise_beats_flat(self):
        rng = random.Random(1)
        noisy = self.fitness.measure(FakeTOP(lambda x, y: (rng.random(), rng.random(), rng.random(), 1)))
        self.assertGreater(noisy['score'], 0.2)

    def test_dark_structure_is_gated_by_exposure(self):
        # A near-black checkerboard (4px cells, one per sample) has real content,
        # but exposure MULTIPLIES it, so the score must stay near zero.
        board = FakeTOP(lambda x, y: ((0.08,) * 3 + (1,)) if (x // 4 + y // 4) % 2 else (0, 0, 0, 1))
        dark = self.fitness.measure(board)
        self.assertGreater(dark['content'], 0.15)
        self.assertLess(dark['score'], 0.05)

    def test_unreadable_top_is_empty_not_a_crash(self):
        class Broken(FakeTOP):
            def sample(self, x, y):
                raise RuntimeError('no GPU')
        self.assertEqual(self.fitness.measure(Broken(None))['samples'], 0)


if __name__ == '__main__':
    unittest.main()
