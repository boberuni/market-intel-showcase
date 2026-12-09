"""One game's valid daily values, read from the stored series."""

from __future__ import annotations

import sqlite3

from marketintel.analysis.params import MethodParams
from marketintel.analysis.windows import daily_from_hours
from marketintel.db import repo
from marketintel.timeutil import DAY


def daily_values(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    start: int,
    end: int,
    params: MethodParams,
) -> tuple[str, dict[int, float]]:
    """A game's valid daily values in ``[start, end)`` and the basis they are on."""
    hours = {
        p.bucket_start: p.players_avg
        for p in repo.series_points(conn, game_id, source, "hour", start=start, end=end - 1)
        if p.players_avg is not None
    }
    from_hours = daily_from_hours(hours, params.valid_day_min_hours)
    vendor = {
        p.bucket_start: p.players_avg
        for p in repo.series_points(conn, game_id, source, "day", start=start, end=end - 1)
        if p.players_avg is not None
    }
    # Same rule as the scoring: whichever resolution has more valid days recently, hourly on a tie.
    recent = end - 14 * DAY
    hourly_recent = sum(1 for d in from_hours if d >= recent)
    vendor_recent = sum(1 for d in vendor if d >= recent)
    if from_hours and hourly_recent >= vendor_recent:
        return "hour", from_hours
    return ("day", vendor) if vendor else ("hour", from_hours)
