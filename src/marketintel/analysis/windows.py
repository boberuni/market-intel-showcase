"""Daily values and matched-slot windows: comparing like with like.

How it works
------------
Player counts swing through the day and the week. Two rules keep those swings from looking
like growth (``docs/methodology.md`` sections 4 to 6):

* **A day only counts if it is complete enough.** An hourly day needs 18 of its 24 buckets.
  A day that fails is *absent*, not repaired.
* **Compare only slots that exist on both sides.** Each hour of the recent window R (days t-1
  to t-3) is paired with the same hour exactly one week earlier (window B, days t-8 to t-10).
  A pair is used only if both hours exist, so a missing night hour drops out of *both* means
  instead of lifting one of them.

All inputs are plain dictionaries ``{bucket_start: players}``; a missing key means "no reading".
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from marketintel.timeutil import DAY, HOUR

WEEK = 7 * DAY


@dataclass(frozen=True)
class MatchedWindows:
    """Means of the recent and baseline windows over the slots present in both."""

    recent: float
    baseline: float
    pairs: int  # slot pairs used
    possible: int  # slot pairs there could be (72 hours, or 3 days)

    @property
    def share(self) -> float:
        return self.pairs / self.possible


@dataclass(frozen=True)
class EarlySignal:
    recent: float  # mean over the matched hours of the last 24 h
    previous: float  # mean over the same hours one day earlier
    pairs: int
    end: int  # the hour the "last 24 hours" end at


def daily_from_hours(hours: Mapping[int, float], min_hours: int) -> dict[int, float]:
    """Daily means from hourly buckets, keeping only days with at least ``min_hours`` buckets.

    A day with a few hours missing is a plain mean of the hours that exist. That is slightly
    biased by *which* hours are missing (methodology section 13, point 12), which is why
    growth itself is computed on matched hours and not from these daily means.
    """
    sums: dict[int, float] = {}
    counts: dict[int, int] = {}
    for t, value in hours.items():
        day = t - t % DAY
        sums[day] = sums.get(day, 0.0) + value
        counts[day] = counts.get(day, 0) + 1
    return {day: sums[day] / n for day, n in counts.items() if n >= min_hours}


def matched_hours(hours: Mapping[int, float], anchor: int) -> MatchedWindows | None:
    """R against B on hour-of-week slots. ``anchor`` is 00:00 UTC of day t (today)."""
    recent = baseline = 0.0
    pairs = 0
    for t in range(anchor - 3 * DAY, anchor, HOUR):
        now_value, then_value = hours.get(t), hours.get(t - WEEK)
        if now_value is not None and then_value is not None:
            recent += now_value
            baseline += then_value
            pairs += 1
    if pairs == 0:
        return None
    return MatchedWindows(recent / pairs, baseline / pairs, pairs, 72)


def matched_days(days: Mapping[int, float], anchor: int) -> MatchedWindows | None:
    """R against B for daily-only games: day t-i is paired with day t-i-7."""
    recent = baseline = 0.0
    pairs = 0
    for i in (1, 2, 3):
        now_value, then_value = days.get(anchor - i * DAY), days.get(anchor - i * DAY - WEEK)
        if now_value is not None and then_value is not None:
            recent += now_value
            baseline += then_value
            pairs += 1
    if pairs == 0:
        return None
    return MatchedWindows(recent / pairs, baseline / pairs, pairs, 3)


def early_signal(
    hours: Mapping[int, float], *, min_span_hours: int, min_pairs: int
) -> EarlySignal | None:
    """The last 24 hours of data against the 24 hours before, on matching hours of the day.

    "The last 24 hours" end at the newest hourly bucket we hold for the game, because history
    is fetched once a day. Returns ``None`` unless the series spans at least ``min_span_hours``
    and at least ``min_pairs`` of the 24 hour pairs exist.
    """
    if not hours:
        return None
    end = max(hours) + HOUR
    if end - min(hours) < min_span_hours * HOUR:
        return None
    recent = previous = 0.0
    pairs = 0
    for t in range(end - DAY, end, HOUR):
        now_value, then_value = hours.get(t), hours.get(t - DAY)
        if now_value is not None and then_value is not None:
            recent += now_value
            previous += then_value
            pairs += 1
    if pairs < min_pairs:
        return None
    return EarlySignal(recent / pairs, previous / pairs, pairs, end)
