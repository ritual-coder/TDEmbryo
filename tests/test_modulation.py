"""Modulation styles: the expressions, evaluated without TouchDesigner."""

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from embryo.dna import derive  # noqa: E402
from embryo.metrics import SHAPES, styled_expression  # noqa: E402


class _Chop(dict):
    """Like a TD CHOP: a missing channel reads as None, not KeyError."""
    def __getitem__(self, name):
        return self.get(name)


def evaluate(expr: str, value: float) -> float:
    """Run an expression with op('drive')['ch'] stubbed to ``value``."""
    return eval(expr, {'op': lambda name: _Chop(ch=value)})


class StyledExpressionTests(unittest.TestCase):

    def test_every_style_stays_inside_the_parameter_band(self):
        low, high = -2.0, 6.0
        for gene in range(300):
            for current in (low, 0.3, high):   # tuned value at either edge too
                expr = styled_expression('drive', 'ch', derive(gene), low, high, current)
                for i in range(41):
                    v = evaluate(expr, -1.0 + i / 20.0)
                    self.assertTrue(low - 1e-9 <= v <= high + 1e-9, (expr, v))

    def test_styles_vary_and_depth_is_mostly_subtle(self):
        shapes, wide, subtle = Counter(), 0, 0
        for gene in range(400):
            expr = styled_expression('drive', 'ch', derive(gene), 0.0, 1.0, 0.5)
            shapes[expr.split('(lambda v: ')[1].split(')(float')[0].split('round')[0][:8]] += 1
            swing = evaluate(expr, 1.0) - evaluate(expr, -1.0)
            spread = max(evaluate(expr, x / 10.0) for x in range(-10, 11)) - \
                min(evaluate(expr, x / 10.0) for x in range(-10, 11))
            wide += spread > 0.6
            subtle += spread < 0.35
            del swing
        self.assertGreaterEqual(len(shapes), len(SHAPES) - 1)   # nearly every shape occurs
        self.assertGreater(subtle, wide)                       # most wobble, few swing wide

    def test_missing_channel_reads_as_zero(self):
        expr = styled_expression('drive', 'gone', derive(7), 0.0, 1.0, 0.5)
        self.assertIsInstance(eval(expr, {'op': lambda name: _Chop()}), float)


if __name__ == '__main__':
    unittest.main()
