"""The small pieces of maths the trend method is built from.

How it works
------------
Every function here is *pure*: numbers in, a number out, no database and no clock. That makes
each one easy to check by hand, and the unit tests do exactly that with the worked examples from
``docs/methodology.md`` section 7.

A function returns ``None`` when its answer is undefined (too few points, a spread of zero).
It never returns 0 to mean "unknown": 0 is a real answer ("no change").
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence


def damped_growth(recent: float, baseline: float, k: float) -> float:
    """``ln((recent + k) / (baseline + k))``: growth rate with small games turned down.

    0 means no change, a decline is the exact negative of the matching rise, and it is defined
    when either side is 0. With k = 100, a game going 5 -> 50 scores 0.36 while 1,000 -> 2,000
    scores 0.65, so tiny numbers cannot produce huge "growth".
    """
    return math.log((recent + k) / (baseline + k))


def signed_log(change: float) -> float:
    """``sign(a) * log10(1 + |a|)``: players gained or lost, squashed so giants don't dominate."""
    return math.copysign(math.log10(1.0 + abs(change)), change) if change else 0.0


def theil_sen(points: Sequence[tuple[float, float]]) -> float | None:
    """Median of the slopes between every pair of points (a trend line one freak day can't bend).

    Returns ``None`` with fewer than two distinct x values.
    """
    slopes = [
        (y2 - y1) / (x2 - x1)
        for i, (x1, y1) in enumerate(points)
        for (x2, y2) in points[i + 1 :]
        if x2 != x1
    ]
    return statistics.median(slopes) if slopes else None


def mad(values: Sequence[float]) -> float | None:
    """Median absolute deviation: the typical distance from the median."""
    if not values:
        return None
    centre = statistics.median(values)
    return statistics.median(abs(v - centre) for v in values)


def robust_z(value: float, baseline: Sequence[float], *, scale_floor: float = 0.0) -> float | None:
    """How unusual ``value`` is next to ``baseline``, using median and MAD.

    Unlike the ordinary z-score, one extreme value cannot inflate the spread it is measured
    against. ``scale_floor`` is a lower limit for the spread: without it, a very steady series
    would call a 2 % wobble "extreme". Returns ``None`` if the spread is zero and no floor is set.
    """
    spread = mad(baseline)
    if spread is None:
        return None
    scale = max(1.4826 * spread, scale_floor)
    if scale <= 0:
        return None
    return (value - statistics.median(baseline)) / scale


def _ranks(values: Sequence[float]) -> list[float]:
    """Rank from 1 (smallest); equal values share the average of their ranks."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        shared = (i + j) / 2 + 1
        for n in range(i, j + 1):
            ranks[order[n]] = shared
        i = j + 1
    return ranks


def spearman(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Rank correlation, -1 to +1: how well two orderings agree. ``None`` if undefined."""
    if len(a) != len(b) or len(a) < 2:
        return None
    ra, rb = _ranks(a), _ranks(b)
    mean_a, mean_b = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(ra, rb, strict=True))
    var_a = sum((x - mean_a) ** 2 for x in ra)
    var_b = sum((y - mean_b) ** 2 for y in rb)
    if var_a == 0 or var_b == 0:
        return None
    return cov / math.sqrt(var_a * var_b)


def precision_at_k(ranked_hits: Sequence[bool], k: int) -> float | None:
    """Of the first ``k`` items of a ranking, the fraction that were hits."""
    top = ranked_hits[:k]
    return sum(top) / len(top) if top else None


def percentile_ranks(values: Sequence[float]) -> list[float]:
    """Each value's position within the group, from 0 (lowest) to 1 (highest)."""
    if len(values) < 2:
        return [0.5] * len(values)
    return [(r - 1) / (len(values) - 1) for r in _ranks(values)]
