"""The market index: telling a game's own growth from a tide that lifts every game.

How it works
------------
A holiday or a platform event raises almost every game at once. To subtract that, we need a
measure of the whole market. Adding up the "top 1,000" each day does not work, because the
list's members change: a game entering the list adds its whole player count to the sum although
nobody new started playing. So the index is a **chain-linked matched panel**
(``docs/methodology.md`` section 7.7):

1. The only data covering the whole top list is the *top-list snapshot* the collector takes
   every few hours (a point-in-time player count per game).
2. For each day, every snapshot is paired with the previous day's snapshot taken at the **same
   hour of day** (within 90 minutes), so the daily rhythm cancels out.
3. Within a pair, only games present in **both** snapshots are added up.
   ``link = players today / players yesterday`` over those games, pooled over the day's pairs.
4. ``index(d) = index(d-1) x link(d)``, starting at 100.

If a day has no matching snapshot pair (the PC was off), there is no link for it. The chain
*breaks* and a new segment starts at 100; index values from different segments are never
compared. Market-relative growth is then simply absent for windows that cross the break.
It is never guessed.
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from marketintel.timeutil import DAY, MINUTE

SNAPSHOT_TOLERANCE = 90 * MINUTE
LOOKBACK_DAYS = 120


@dataclass(frozen=True)
class Snapshot:
    taken_at: int
    players: Mapping[int, int]  # game_id -> players at that moment


@dataclass(frozen=True)
class IndexPoint:
    day: int
    link: float | None  # None on the first day of a segment
    index_value: float
    segment: int
    panel_games: int
    snapshot_pairs: int


def load_top_snapshots(
    conn: sqlite3.Connection, source: str, *, until: int, as_known_at: int | None = None
) -> list[Snapshot]:
    """Top-list snapshots of the last ``LOOKBACK_DAYS``, one per collector run."""
    cutoff = until if as_known_at is None else min(until, as_known_at)
    rows = conn.execute(
        "SELECT run_id, ingested_at, game_id, players FROM list_observations"
        " WHERE list_kind = 'top' AND source = ? AND ingested_at BETWEEN ? AND ?"
        " AND game_id IS NOT NULL AND players IS NOT NULL",
        (source, cutoff - LOOKBACK_DAYS * DAY, cutoff),
    ).fetchall()
    # The ten pages of one snapshot are fetched a few seconds apart; the run id ties them together.
    grouped: dict[int, tuple[int, dict[int, int]]] = {}
    for run_id, ingested_at, game_id, players in rows:
        key = int(run_id) if run_id is not None else -int(ingested_at)
        taken_at, values = grouped.get(key, (int(ingested_at), {}))
        values[int(game_id)] = int(players)
        grouped[key] = (min(taken_at, int(ingested_at)), values)
    return sorted((Snapshot(t, v) for t, v in grouped.values()), key=lambda s: s.taken_at)


def compute_index(snapshots: Sequence[Snapshot]) -> dict[int, IndexPoint]:
    """Chain the daily links into an index. Returns ``{day: IndexPoint}``."""
    by_day: dict[int, list[Snapshot]] = {}
    for snap in snapshots:
        by_day.setdefault(snap.taken_at - snap.taken_at % DAY, []).append(snap)

    points: dict[int, IndexPoint] = {}
    segment = 0
    for day in sorted(by_day):
        previous = list(by_day.get(day - DAY, []))
        today_sum = yesterday_sum = 0
        pairs = 0
        panel: set[int] = set()
        for snap in by_day[day]:
            # The closest not-yet-used snapshot from yesterday at the same hour of day.
            best = min(previous, key=lambda p: abs(snap.taken_at - DAY - p.taken_at), default=None)
            if best is None or abs(snap.taken_at - DAY - best.taken_at) > SNAPSHOT_TOLERANCE:
                continue
            previous.remove(best)
            common = snap.players.keys() & best.players.keys()
            if not common:
                continue
            today_sum += sum(snap.players[g] for g in common)
            yesterday_sum += sum(best.players[g] for g in common)
            panel |= common
            pairs += 1
        before = points.get(day - DAY)
        if pairs and yesterday_sum > 0 and before is not None:
            link = today_sum / yesterday_sum
            points[day] = IndexPoint(
                day, link, before.index_value * link, before.segment, len(panel), pairs
            )
        else:
            # Nothing to chain onto: this day becomes the base (100) of a new segment.
            segment += 1
            points[day] = IndexPoint(day, None, 100.0, segment, 0, 0)
    return points


def market_growth(index: Mapping[int, IndexPoint], anchor: int) -> float | None:
    """``ln(mean index over R / mean index over B)`` for the windows ending at ``anchor``.

    ``None`` unless all six days exist in one unbroken segment.
    """
    recent = [index.get(anchor - i * DAY) for i in (1, 2, 3)]
    baseline = [index.get(anchor - i * DAY) for i in (8, 9, 10)]
    present = [p for p in recent + baseline if p is not None]
    if len(present) < 6 or len({p.segment for p in present}) != 1:
        return None
    r = sum(p.index_value for p in present[:3]) / 3
    b = sum(p.index_value for p in present[3:]) / 3
    return math.log(r / b)


def store_index(
    conn: sqlite3.Connection, source: str, index: Mapping[int, IndexPoint], now: int
) -> None:
    """Replace the stored index for ``source`` (call inside a transaction)."""
    conn.execute("DELETE FROM market_index WHERE source = ?", (source,))
    conn.executemany(
        "INSERT INTO market_index (source, day, link, index_value, segment, panel_games,"
        " snapshot_pairs, computed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (source, p.day, p.link, p.index_value, p.segment, p.panel_games, p.snapshot_pairs, now)
            for p in index.values()
        ],
    )
