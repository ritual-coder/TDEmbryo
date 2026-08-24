"""Scoring an expressed genome, so selection can be automatic.

Mutation and crossover are only half of an evolutionary loop; the other half is
deciding which offspring is better. This module turns the rendered output into
a handful of numbers and a single score, which is enough to rank seeds, to hill
climb, or to drive a search from outside TouchDesigner entirely.

The metrics are deliberately about *whether there is anything worth looking at*
rather than about taste. Nothing here knows what a good image is; it knows what
an empty one looks like, and the difference turns out to carry most of the
signal — the failure mode of a generative graph is overwhelmingly "flat grey",
not "beautiful but wrong".

No TouchDesigner import: the only thing this needs from a TOP is ``sample()``,
so the maths is testable on its own.
"""

from __future__ import annotations

import math

from . import config
from .log import Log


class Fitness:
    """Measures a TOP and reduces it to one comparable number."""

    def __init__(self, log: Log, grid: int = config.FITNESS_GRID,
                 weights: dict | None = None):
        self.log = log
        self.grid = max(4, int(grid))
        self.weights = dict(weights or config.FITNESS_WEIGHTS)

    # ------------------------------------------------------------------

    def measure(self, top) -> dict:
        """Score one TOP.  Returns the metrics plus a combined ``score``.

        Sampled on a grid rather than read wholesale through a toptoCHOP: the
        CHOP route is a few times cheaper per pixel but needs two extra
        operators wired up and cleaned up mid-build, and at these grid sizes
        the whole measurement costs a couple of milliseconds either way --
        nothing next to the ~100 ms it takes to build the network being scored.
        """
        pixels = self._read(top)
        if not pixels:
            return self._empty('could not sample the output')

        lum = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in pixels]
        n = len(lum)
        mean = sum(lum) / n

        variance = sum((v - mean) ** 2 for v in lum) / n
        contrast = math.sqrt(variance)
        span = max(lum) - min(lum)
        colour = sum(max(p) - min(p) for p in pixels) / n
        detail = self._detail(lum)
        entropy = self._entropy(lum)
        # Peaks at mid grey, falls off towards black or blown white.
        exposure = max(0.0, 1.0 - 2.0 * abs(mean - 0.5))

        metrics = {
            'mean': mean,
            'range': span,
            'contrast': _unit(contrast / 0.35),
            'detail': _unit(detail / 0.20),
            'entropy': entropy,
            'colour': _unit(colour / 0.40),
            'exposure': exposure,
        }
        metrics['content'] = self._combine(metrics)
        # Exposure gates rather than contributes: see FITNESS_EXPOSURE_GAIN.
        metrics['score'] = (metrics['content'] * exposure
                            if config.FITNESS_EXPOSURE_GAIN else
                            self._combine(dict(metrics, exposure=exposure)))
        metrics['samples'] = n
        return metrics

    # ------------------------------------------------------------------

    def _read(self, top) -> list:
        """A grid of RGB triples, or an empty list if the TOP is unreadable."""
        try:
            width, height = int(top.width), int(top.height)
        except Exception:
            return []
        if width < 2 or height < 2:
            return []

        n = self.grid
        out = []
        try:
            for j in range(n):
                y = min(height - 1, (height * (2 * j + 1)) // (2 * n))
                for i in range(n):
                    x = min(width - 1, (width * (2 * i + 1)) // (2 * n))
                    px = top.sample(x=x, y=y)
                    out.append((px[0], px[1], px[2]))
        except Exception as exc:
            self.log.error('could not sample the output', exc)
            return []
        return out

    def _detail(self, lum: list) -> float:
        """Mean absolute difference between neighbouring samples.

        Separates structure from a smooth gradient: both can have plenty of
        contrast, but only one changes from pixel to pixel.
        """
        n = self.grid
        total = 0.0
        count = 0
        for j in range(n):
            row = j * n
            for i in range(n):
                here = lum[row + i]
                if i + 1 < n:
                    total += abs(here - lum[row + i + 1]); count += 1
                if j + 1 < n:
                    total += abs(here - lum[row + n + i]); count += 1
        return total / count if count else 0.0

    @staticmethod
    def _entropy(lum: list, bins: int = 16) -> float:
        """Shannon entropy of the luminance histogram, normalised to 0..1.

        High when the image uses its whole tonal range, low when it piles up in
        one bin -- which is what a washed-out result does.
        """
        hist = [0] * bins
        for v in lum:
            idx = int(min(max(v, 0.0), 0.999999) * bins)
            hist[idx] += 1
        n = len(lum)
        acc = 0.0
        for count in hist:
            if count:
                p = count / n
                acc -= p * math.log(p, 2)
        return acc / math.log(bins, 2)

    def _combine(self, metrics: dict) -> float:
        total = 0.0
        weight = 0.0
        for key, w in self.weights.items():
            if key in metrics:
                total += w * metrics[key]
                weight += w
        return total / weight if weight else 0.0

    def _empty(self, reason: str) -> dict:
        return {'mean': 0.0, 'range': 0.0, 'contrast': 0.0, 'detail': 0.0,
                'entropy': 0.0, 'colour': 0.0, 'exposure': 0.0,
                'content': 0.0, 'score': 0.0, 'samples': 0, 'note': reason}


def _unit(value: float) -> float:
    """Clamp to 0..1."""
    if value != value:          # NaN
        return 0.0
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)
