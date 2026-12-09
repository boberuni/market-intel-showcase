"""Catch-up windows: how many days of history to request so nothing slips through.

How it works
------------
Providers only let us ask for "the last N days" (CCUCheck: ``days`` ≤ 30 on the free key).
For each game we remember ``covered_to``: the end of the period we've already fetched. The next
request asks for::

    days = ceil((now - covered_to) / 1 day) + overlap_days      (clamped to 1..max_days)

* A game fetched yesterday asks for 1 + 1 = 2 days.
* After a 5-day outage, the **same single request** asks for 6 days, so catching up costs no
  extra calls.
* The 1-day overlap re-reads data we already have. Versioned storage turns that into
  "confirmed" instead of duplicates, and it catches late corrections by the provider.
* A never-fetched game asks for the full window (a backfill).
* If ``now - covered_to`` exceeds the window, the part older than ``max_days`` can no longer
  be fetched. That is reported as a **permanent gap**, so it is visible rather than silently
  missing.

This is a pure function, so it is trivial to test.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from marketintel.timeutil import DAY


@dataclass(frozen=True)
class Window:
    days: int
    gap: tuple[int, int] | None  # (gap_from, gap_to) that can never be back-filled


def history_window(covered_to: int | None, now: int, *, max_days: int, overlap_days: int) -> Window:
    if max_days < 1:
        raise ValueError("max_days must be >= 1")
    if covered_to is None:
        return Window(days=max_days, gap=None)
    behind_days = max(0, math.ceil((now - covered_to) / DAY))
    wanted = behind_days + overlap_days
    if wanted <= max_days:
        return Window(days=max(1, wanted), gap=None)
    earliest_fetchable = now - max_days * DAY
    if covered_to >= earliest_fetchable:  # only the overlap doesn't fit; nothing is lost
        return Window(days=max_days, gap=None)
    return Window(days=max_days, gap=(covered_to, earliest_fetchable))
