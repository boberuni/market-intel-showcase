"""Performance at the planned scale: 1,000 games x 90 days of hourly data (2.16 M rows).

Run with ``uv run pytest -m perf -s``. Not part of the default run (it takes about a minute).
The numbers printed here are what ``docs/performance.md`` records; that file also lists the machine.

What is measured, and why it matters:

* **bulk load** through the real write path (``repo.upsert_series``, one transaction per game, the
  same way the collector writes), not a raw ``executemany``, so the number reflects reality;
* **one game's 90-day series** read, which is what the dashboard's Game page will do;
* **daily aggregation for every game**, which is what Phase 2's trend job will do once a day.
"""

from __future__ import annotations

import math
import sqlite3
import time
from pathlib import Path

import pytest

from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.db.mode import open_database
from marketintel.sources.base import GameRef, Series, SeriesPoint
from marketintel.timeutil import DAY, HOUR

pytestmark = pytest.mark.perf

GAMES = 1_000
DAYS = 90
T0 = 1_790_000_000 - (1_790_000_000 % DAY)

DAILY_AGG_SQL = """
SELECT game_id, bucket_start / 86400 AS day, AVG(players_avg), MAX(players_peak), COUNT(*)
FROM series_versions
WHERE source = ? AND resolution = 'hour' AND is_current = 1
GROUP BY game_id, day
"""


def _series(game: int) -> Series:
    base = 50 + (game * 7919) % 20_000
    pts = []
    for h in range(DAYS * 24):
        t = T0 + h * HOUR
        if (game * 31 + h * 17) % 53 == 0:  # ~2% missing buckets, like the real thing
            continue
        v = base * (1 + 0.4 * math.sin(2 * math.pi * (h % 24) / 24))
        pts.append(SeriesPoint(t, round(v, 1), int(v * 1.2)))
    return Series(
        ref=GameRef(place_id=game),
        resolution="hour",
        as_of=None,
        range_from=T0,
        range_to=T0 + DAYS * DAY,
        points=tuple(pts),
    )


@pytest.fixture(scope="module")
def loaded(tmp_path_factory: pytest.TempPathFactory) -> tuple[sqlite3.Connection, float, int]:
    path: Path = tmp_path_factory.mktemp("perf") / "perf.db"
    conn = open_database(path, "demo", T0)
    series = [_series(g) for g in range(1, GAMES + 1)]  # built before timing starts
    with transaction(conn):
        ids = [
            repo.resolve_game(conn, GameRef(place_id=g), source="synthetic", via="perf", now=T0)
            for g in range(1, GAMES + 1)
        ]
    start = time.perf_counter()
    for gid, s in zip(ids, series, strict=True):
        with transaction(conn):
            repo.upsert_series(conn, gid, "synthetic", s, T0 + DAYS * DAY)
    elapsed = time.perf_counter() - start
    rows = int(conn.execute("SELECT COUNT(*) FROM series_versions").fetchone()[0])
    conn.execute("ANALYZE")
    return conn, elapsed, rows


def test_bulk_load_under_60s(loaded: tuple[sqlite3.Connection, float, int]) -> None:
    _conn, elapsed, rows = loaded
    print(f"\nbulk load: {rows:,} rows in {elapsed:.1f} s ({rows / elapsed:,.0f} rows/s)")
    assert rows > 2_000_000
    assert elapsed < 60


def test_single_series_query_under_50ms(loaded: tuple[sqlite3.Connection, float, int]) -> None:
    conn, _, _ = loaded
    timings = []
    for gid in (1, 250, 500, 750, 1000):
        start = time.perf_counter()
        pts = repo.series_points(conn, gid, "synthetic", "hour")
        timings.append(time.perf_counter() - start)
        assert len(pts) > 2000
    worst = max(timings) * 1000
    print(
        f"\nsingle 90-day series: worst {worst:.1f} ms, median "
        f"{sorted(timings)[2] * 1000:.1f} ms (5 games)"
    )
    assert worst < 50


def test_as_known_at_query_under_50ms(loaded: tuple[sqlite3.Connection, float, int]) -> None:
    conn, _, _ = loaded
    start = time.perf_counter()
    pts = repo.series_points(conn, 500, "synthetic", "hour", as_known_at=T0 + DAYS * DAY)
    ms = (time.perf_counter() - start) * 1000
    print(f"\nas-known-at 90-day series: {ms:.1f} ms")
    assert len(pts) > 2000
    assert ms < 50


def test_daily_aggregation_all_games_under_10s(
    loaded: tuple[sqlite3.Connection, float, int],
) -> None:
    conn, _, _ = loaded
    plan = " / ".join(
        r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + DAILY_AGG_SQL, ("synthetic",))
    )
    start = time.perf_counter()
    rows = conn.execute(DAILY_AGG_SQL, ("synthetic",)).fetchall()
    elapsed = time.perf_counter() - start
    print(f"\ndaily aggregation: {len(rows):,} game-days in {elapsed:.2f} s\n  plan: {plan}")
    assert len(rows) == GAMES * DAYS
    assert elapsed < 10


def test_database_size(loaded: tuple[sqlite3.Connection, float, int]) -> None:
    conn, _, rows = loaded
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0] * pages
    print(f"\ndatabase size: {size / 1e6:.0f} MB for {rows:,} rows ({size / rows:.0f} bytes/row)")
