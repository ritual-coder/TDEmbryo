"""Metric genes -> parameter values.

The interesting problem here is not randomness, it is restraint.  A
TouchDesigner operator exposes plenty of numeric parameters that are not
aesthetic dials at all -- resolution, pixel format, instance counts, division
counts.  v1 accepted anything matching ``isNumber and not readOnly``, which
meant a seed could set a TOP's resolution to an arbitrary value or ask a Sphere
SOP for tens of thousands of rows.  This module filters first and randomises
second, and reports what it refused so the behaviour is inspectable.
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from . import config
from .dna import derive, derive_unit
from .log import Log

if TYPE_CHECKING:  # `builder` needs td; this module does not.
    from .builder import Cell


class MetricAssigner:
    """Applies a genome's metric genes to the expressed network."""

    def __init__(self, log: Log,
                 pars_per_node: tuple[int, int] = config.PARS_PER_NODE,
                 par_range: float = config.DEFAULT_METRIC_RANGE):
        self.log = log
        #: Symmetric bound on every mutated value. See config.DEFAULT_METRIC_RANGE.
        self.par_range = par_range
        self.pars_per_node = pars_per_node
        self._cache: dict[str, list[str]] = {}
        #: [(cell, [Par, ...])] recorded by apply(), reused by bind_modulation().
        self._assigned: list = []

    # ------------------------------------------------------------------

    def apply(self, cells: list['Cell']) -> int:
        """Assign parameters across every mutable cell.  Returns the count."""
        assigned = 0
        touched = 0
        self._assigned = []
        for cell in cells:
            # A neutral gene contributes nothing to the result, so tuning it
            # would burn genes on something invisible -- and animating it would
            # make an inert node cook for no reason.
            if not cell.mutable or not cell.alive or not cell.active:
                continue
            assigned += self._apply_to_cell(cell)
            touched += 1
        self.log.info(f'Assigned {assigned} parameter(s) across {touched} node(s).')
        return assigned

    # ------------------------------------------------------------------

    def bind_modulation(self, drive_name: str, channels: list[str],
                        fraction: float, exclude_ids: set | None = None,
                        max_nodes: int = 0, style_gene: int = 0) -> int:
        """Turn a share of the assigned constants into CHOP-driven expressions.

        This is what lets the CHOP branch reach the whole network.  Each
        binding is written as a parameter EXPRESSION rather than a computed
        value, so TouchDesigner draws it as a dashed line and the dependency is
        visible in the network instead of hidden in a number.

        ``max_nodes`` caps how many NODES may be animated (0 = no cap).  The
        cap is applied to whole nodes rather than to individual parameters, so
        an animated node still moves properly instead of having one parameter
        of three twitching.

        ``exclude_ids`` must contain every operator the drive itself depends
        on.  Modulating one of those closes a cook dependency loop: the drive
        is fed by the CHOP chain, so binding a CHOP node's own Frequency to the
        drive makes each side wait for the other and TouchDesigner reds out the
        branch.  The CHOP chain is the modulator; it is not a candidate for
        being modulated.

        Must run after the drive CHOP exists, otherwise every expression
        references a missing operator.

        ``style_gene`` 0 is the classic binding: linear, full range, channels
        spread evenly -- byte-for-byte what earlier versions wrote. Non-zero
        (the genome's modulation-style switch, on once mutated) gives each
        parameter a shape and a depth around its own tuned value, and couples
        the bindings into 1-3 gestures that share a channel.
        """
        if not channels or fraction <= 0.0:
            return 0

        exclude_ids = exclude_ids or set()
        skipped = 0

        # Pass one: work out which parameters WOULD be bound, per cell.
        eligible: list = []
        for cell, pars in self._assigned:
            if not cell.alive:
                continue
            try:
                if cell.op.id in exclude_ids:
                    skipped += 1
                    continue
            except Exception:
                continue
            wanted = []
            for par in pars:
                try:
                    if par.isInt and not config.MODULATE_INTS:
                        continue
                    if derive_unit(cell.metric_gene, 'modulate', par.name) >= fraction:
                        continue
                    low, high = self._range_for(par)
                    if low >= high:
                        continue
                    wanted.append((par, low, high))
                except Exception:
                    continue
            if wanted:
                eligible.append((cell, wanted))

        # Pass two: honour the node cap. Ranking is genome-derived rather than
        # positional, so the chosen nodes are reproducible for a seed and are
        # spread through the graph instead of clustering at the start of it.
        capped = 0
        if max_nodes and 0 < max_nodes < len(eligible):
            # Genome nodes take the budget before the builder's own scaffolding.
            # Without this, a low Maxanimated is spent on converge nulls and
            # repair generators: measured over five seeds at Maxanimated 2, two
            # of them animated NOTHING but converge nodes, so the CHOP branch
            # looked inert even though it was wired and driving parameters.
            eligible.sort(key=lambda item: (
                0 if item[0].role == 'body' else 1,
                derive(item[0].metric_gene, 'animrank')))
            capped = len(eligible) - max_nodes
            eligible = eligible[:max_nodes]

        # Pass three: hand out channels EVENLY.
        #
        # Hashing each parameter to a channel independently -- the obvious
        # approach, and what this did first -- collides badly at these sizes.
        # Measured with 4 channels and 7 parameters it produced [0, 5, 0, 2]:
        # two channels unused while a third drove five parameters in lockstep.
        # With 10 channels and 18 parameters, [0, 6, 2, 2, 2, 2, 1, 1, 0, 2].
        #
        # Walking an ordered list instead guarantees every channel gets either
        # floor(n/k) or ceil(n/k) parameters. The ORDER is genome-derived, so
        # which parameter lands on which channel still varies with the seed and
        # is still reproducible; only the imbalance goes away. The starting
        # offset is genome-derived too, otherwise channel 0 would always take
        # the first binding of every build.
        bindings = [(cell, par, low, high)
                    for cell, wanted in eligible
                    for (par, low, high) in wanted]
        bindings.sort(key=lambda b: derive(b[0].metric_gene, 'modorder', b[1].name))

        offset = 0
        if bindings:
            offset = derive(bindings[0][0].metric_gene, 'modoffset') % len(channels)

        # Gestures: with styles on, the bindings share 1-3 genome-picked
        # channels, so parameters move TOGETHER (scale with rotation with
        # colour) instead of each wobbling on its own channel.
        gesture = gesture_channels(channels, style_gene) if style_gene else channels

        bound = 0
        for index, (cell, par, low, high) in enumerate(bindings):
            try:
                channel = gesture[(index + offset) % len(gesture)]
                if style_gene:
                    par.expr = styled_expression(
                        drive_name, channel, derive(style_gene, cell.metric_gene, par.name),
                        low, high, float(par.eval()))
                    bound += 1
                    continue
                centre = (low + high) * 0.5
                half = (high - low) * 0.5
                # The drive is already folded into [-1, 1], so centre +/- half
                # spans exactly the range the constant would have used.
                # `or 0`: a channel that vanished (Drivechop deleted or renamed
                # after the build) reads as 0 instead of erroring None * float.
                par.expr = (f"(op('{drive_name}')['{channel}'] or 0) * {half:.6g} "
                            f"+ {centre:.6g}")
                bound += 1
            except Exception as exc:
                self.log.error(f'could not modulate {par.name}', exc)
        if bound or skipped or capped:
            notes = []
            if skipped:
                notes.append(f'{skipped} feed the drive')
            if capped:
                notes.append(f'{capped} over the Maxanimated cap')
            note = f' ({"; ".join(notes)} left static)' if notes else ''
            self.log.info(f'{bound} parameter(s) on {len(eligible)} node(s) '
                          f'are CHOP-driven{note}.')
        return bound

    def _apply_to_cell(self, cell: 'Cell') -> int:
        candidates = [p for p in self._mutable_pars(cell.op)
                      if p.name not in cell.locked]   # hand-set in the pool: kept
        if cell.spec is not None and cell.spec.op_type.startswith(config.COMP_GENE_PREFIX):
            # Your COMP's own controls, never TouchDesigner's COMP settings.
            candidates = [p for p in candidates if p.isCustom]
        if not candidates:
            return 0

        # A private generator seeded from this cell's own gene: the values a
        # node receives depend only on its own DNA, never on how many nodes
        # happened to be processed before it.
        rng = random.Random(cell.metric_gene)

        low, high = self.pars_per_node
        count = min(len(candidates), rng.randint(low, high))
        rng.shuffle(candidates)

        chosen = candidates[:count]
        self._assigned.append((cell, chosen))

        assigned = 0
        for par in chosen:
            if self._assign(par, rng):
                assigned += 1
        return assigned

    # ------------------------------------------------------------------

    def _mutable_pars(self, op) -> list:
        """Numeric parameters that are safe and meaningful to randomise."""
        try:
            all_pars = op.pars()
        except Exception:
            return []

        keep = []
        for par in all_pars:
            try:
                if not par.isNumber or par.readOnly:
                    continue
                if par.isPulse or par.isMomentary or par.isMenu:
                    continue
                if par.name.lower() in config.BLOCKED_PAR_NAMES:
                    continue
                page = getattr(par, 'page', None)
                if page is not None and getattr(page, 'name', '') in config.BLOCKED_PAGES:
                    continue
                # Never stomp a parameter the user has bound, exported to, or
                # driven with an expression -- that is authored intent, and
                # overwriting it silently breaks their patch.
                mode = getattr(par, 'mode', None)
                if mode is not None and getattr(mode, 'name', 'CONSTANT') != 'CONSTANT':
                    continue
                # A greyed-out parameter does nothing; spending a gene on it
                # just makes the network look less responsive to its DNA.
                if not getattr(par, 'enable', True):
                    continue
                keep.append(par)
            except Exception:
                continue
        return keep

    def _assign(self, par, rng: random.Random) -> bool:
        try:
            if par.isToggle:
                par.val = 1 if rng.random() < 0.5 else 0
                return True

            low, high = self._range_for(par)
            if low >= high:
                return False

            value = rng.uniform(low, high)
            par.val = int(round(value)) if par.isInt else value
            return True
        except Exception as exc:
            self.log.error(f'could not set {par.owner.name}.{par.name}', exc)
            return False

    def _range_for(self, par) -> tuple[float, float]:
        """The band a parameter is allowed to be randomised within.

        Starts from the UI slider range (``normMin``/``normMax``), which is the
        designer's own statement of "this is the useful span".  That range is
        then clamped: globally to ``Metricrange`` (:attr:`par_range`), and much
        harder for parameters whose name marks them as an allocation count.
        """
        low = _as_float(getattr(par, 'normMin', None), config.DEFAULT_PAR_RANGE[0])
        high = _as_float(getattr(par, 'normMax', None), config.DEFAULT_PAR_RANGE[1])
        if low >= high:
            low, high = config.DEFAULT_PAR_RANGE

        name = par.name.lower()
        if any(token in name for token in config.COUNT_LIKE_TOKENS):
            # A count is an allocation, not an aesthetic dial: it keeps its own
            # hard limit whatever Metricrange is set to.
            clamp_low, clamp_high = config.COUNT_CLAMP
        else:
            bound = abs(float(self.par_range))
            clamp_low, clamp_high = -bound, bound

        low = max(low, clamp_low)
        high = min(high, clamp_high)

        # Respect the parameter's own hard limits if it declares them.
        try:
            if getattr(par, 'clampMin', False):
                low = max(low, float(par.min))
            if getattr(par, 'clampMax', False):
                high = min(high, float(par.max))
        except Exception:
            pass

        return low, high


#: How a drive value v in [-1, 1] is shaped before it moves a parameter.
#: Every shape maps [-1, 1] into [-1, 1], so the result never leaves the
#: parameter's band. ``(name, template, weight)``; {n}/{t}/{k} are filled per
#: binding from the gene.
SHAPES = (
    ('linear', 'v', 3),
    ('eased', 'v*abs(v)', 2),                              # slow, then sudden
    ('root', 'abs(v)**0.5*(1 if v >= 0 else -1)', 1),      # sudden, then slow
    ('stepped', 'round(v*{n})/{n}', 2),                    # jumps, rhythmic
    ('gate', '(1 if v > {t} else -1)', 1),                 # snaps on a threshold
    ('inverted', '-v', 1),
    ('rectified', 'abs(v)*2-1', 1),                        # bounces
    ('wrapped', '((v*{k}+1) % 2)-1', 1),                   # keeps cycling round
)


def gesture_channels(channels: list, style_gene: int) -> list:
    """The 1-3 drive channels a styled genome's animation shares.

    One function for the parameter bindings AND the geometry spin, so the
    spin turns with the same gesture as everything else.
    """
    count = 1 + derive(style_gene, 'gestures') % min(3, len(channels))
    return sorted(channels, key=lambda ch: derive(style_gene, 'gesture', ch))[:count]


def styled_expression(drive: str, channel: str, gene: int, low: float, high: float,
                      current: float) -> str:
    """A shaped, depth-limited modulation expression for one parameter.

    Depth is skewed small (``0.08 + 0.92 u^2``: median ~0.31): most parameters
    wobble around the value their metric gene tuned, a few swing wide -- the
    contrast is what reads as intent. The band is centred on that tuned value,
    pushed inward just enough to stay inside ``[low, high]``.
    """
    total = sum(weight for _, _, weight in SHAPES)
    pick = derive(gene, 'shape') % total
    for name, template, weight in SHAPES:
        if pick < weight:
            break
        pick -= weight
    shape = template.format(n=2 + derive(gene, 'steps') % 3,
                            t=round(derive_unit(gene, 'gate') - 0.5, 3),
                            k=2 + derive(gene, 'wrap') % 3)
    depth = 0.08 + 0.92 * derive_unit(gene, 'depth') ** 2
    amp = (high - low) * 0.5 * depth
    centre = min(max(current, low + amp), high - amp)
    # Shrink AFTER clamping the centre: the expression prints 6 significant
    # digits, and a band touching the edge rounded to -2.000003 against a
    # floor of -2 in testing. 0.1% of the swing is far above that rounding.
    amp *= 0.999
    return (f"{centre:.6g} + {amp:.6g} * (lambda v: {shape})"
            f"(float(op('{drive}')['{channel}'] or 0))")


def _as_float(value, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result or result in (float('inf'), float('-inf')):
        return default
    return result
