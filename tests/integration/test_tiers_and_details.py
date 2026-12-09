"""Tiers, the warm tier's batched daily history, the stats/changes jobs and the list endpoints.

The default test world (60 games) fits entirely in the hot tier, so these tests shrink the tier
sizes to force games into warm and cold.
"""

from __future__ import annotations

import dataclasses
import random
import sqlite3
from collections.abc import Iterator

import pytest

from marketintel.collect.runner import RunReport, run_collection
from marketintel.config import Settings
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.demo.world import World
from marketintel.sources.base import GameRef
from marketintel.timeutil import DAY, SimClock, day_start
from marketintel.wiring import Collector, build_collector

LISTS = ["charts", "rising", "top", "tiering"]


def _small(
    settings: Settings, clock: SimClock, world: World, conn: sqlite3.Connection, hot: int, warm: int
) -> Collector:
    s = dataclasses.replace(settings, hot_max=hot, warm_max=warm)
    return build_collector(s, clock, "synthetic", conn=conn, world=world, rng=random.Random(0))


@pytest.fixture
def tiered(
    settings: Settings, clock: SimClock, world: World, demo_conn: sqlite3.Connection
) -> Iterator[Collector]:
    c = _small(settings, clock, world, demo_conn, hot=6, warm=20)
    yield c
    c.close()


def _run(c: Collector, only: list[str]) -> RunReport:
    return run_collection(
        c.conn, c.ctx, c.budget, only=only, requests_counter=lambda: c.client.requests_sent
    )


def _tiers(conn: sqlite3.Connection) -> dict[str, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT tier, COUNT(*) FROM games GROUP BY tier")}


# ----------------------------------------------------------------------------- tiers


def test_tiers_respect_their_limits(tiered: Collector) -> None:
    _run(tiered, LISTS)
    t = _tiers(tiered.conn)
    assert t["hot"] == 6 and t["warm"] == 20 and t["cold"] > 0


def test_a_watched_game_is_always_hot(tiered: Collector, clock: SimClock) -> None:
    _run(tiered, LISTS)
    cold = repo.games_in_tier(tiered.conn, "cold")[0]
    with transaction(tiered.conn):
        repo.watch(tiered.conn, cold, clock.now(), note="test")
    _run(tiered, ["tiering"])
    assert cold in repo.games_in_tier(tiered.conn, "hot")
    assert _tiers(tiered.conn)["hot"] == 6  # it took a slot; the limit still holds


def test_unseen_games_go_dormant_but_watched_ones_stay(tiered: Collector, clock: SimClock) -> None:
    _run(tiered, LISTS)
    keep = repo.games_in_tier(tiered.conn, "hot")[0]
    with transaction(tiered.conn):
        repo.watch(tiered.conn, keep, clock.now())
    clock.advance(20 * DAY)  # nothing has appeared on any list for 20 days
    _run(tiered, ["tiering"])
    t = _tiers(tiered.conn)
    assert t.get("hot") == 1 and repo.games_in_tier(tiered.conn, "hot") == [keep]
    assert t.get("dormant", 0) > 0 and "warm" not in t


# ----------------------------------------------------------------------------- warm history


def test_warm_games_get_daily_history_eight_per_request(
    tiered: Collector, world: World, clock: SimClock
) -> None:
    _run(tiered, LISTS)
    warm = repo.games_in_tier(tiered.conn, "warm")
    before = tiered.client.requests_sent
    report = _run(tiered, ["warm_history"])
    assert report.outcomes[0].status == "ok"
    assert tiered.client.requests_sent - before == 3  # 20 games = 8 + 8 + 4
    endpoints = {
        r[0]
        for r in tiered.conn.execute(
            "SELECT endpoint FROM fetch_log WHERE run_id = ?", (tiered.ctx.run_id,)
        )
    }
    assert endpoints == {"/compare"}

    today = day_start(clock.now())
    for gid in warm:
        g = world.by_place[repo.game_ref(tiered.conn, gid).place_id or 0]
        pts = repo.series_points(tiered.conn, gid, "synthetic", "day")
        assert pts, "every warm game should have a daily series"
        assert all(p.bucket_start < today for p in pts)  # complete days only
        for p in pts:
            avg, peak = world.daily(g, p.bucket_start)
            assert (p.players_avg, p.players_peak) == (avg, peak)
        # A day the world could not report is absent, not zero.
        missing = [d for d in range(today - 30 * DAY, today, DAY) if world.daily(g, d)[0] is None]
        assert not ({p.bucket_start for p in pts} & set(missing))
    # No warm game was given hourly data it should not have.
    hourly = tiered.conn.execute(
        "SELECT COUNT(*) FROM series_versions WHERE resolution = 'hour'"
    ).fetchone()[0]
    assert hourly == 0


def test_warm_history_next_day_adds_only_the_new_day(tiered: Collector, clock: SimClock) -> None:
    _run(tiered, LISTS)
    _run(tiered, ["warm_history"])
    rows = tiered.conn.execute("SELECT COUNT(*) FROM series_versions").fetchone()[0]
    warm = len(repo.games_in_tier(tiered.conn, "warm"))
    clock.advance(DAY)
    report = _run(tiered, ["warm_history"])
    assert report.outcomes[0].status == "ok"
    after = tiered.conn.execute("SELECT COUNT(*) FROM series_versions").fetchone()[0]
    assert 0 < after - rows <= warm  # at most one new day each; the overlap day was confirmed
    params = [
        r[0]
        for r in tiered.conn.execute(
            "SELECT params FROM fetch_log WHERE run_id = ?", (tiered.ctx.run_id,)
        )
    ]
    assert params and all('"days": 2' in p or '"days":2' in p for p in params)


def test_a_single_warm_game_uses_the_history_endpoint(
    settings: Settings, clock: SimClock, world: World, demo_conn: sqlite3.Connection
) -> None:
    c = _small(settings, clock, world, demo_conn, hot=6, warm=1)  # /compare needs 2+ games
    try:
        _run(c, LISTS)
        report = _run(c, ["warm_history"])
        assert report.outcomes[0].status == "ok"
        (gid,) = repo.games_in_tier(c.conn, "warm")
        assert repo.series_points(c.conn, gid, "synthetic", "day")
        endpoint = c.conn.execute(
            "SELECT endpoint FROM fetch_log WHERE run_id = ?", (c.ctx.run_id,)
        ).fetchone()[0]
        assert "history" in endpoint
    finally:
        c.close()


def test_one_unknown_game_does_not_lose_the_rest_of_its_batch(
    tiered: Collector, clock: SimClock
) -> None:
    _run(tiered, LISTS)
    with transaction(tiered.conn):  # a game the vendor no longer knows, still in the warm tier
        ghost = repo.resolve_game(
            tiered.conn, GameRef(place_id=123), source="synthetic", via="test", now=clock.now()
        )
        repo.set_tier(tiered.conn, ghost, "warm", "test", clock.now())
    warm = repo.games_in_tier(tiered.conn, "warm")
    assert len(warm) == 21
    outcome = _run(tiered, ["warm_history"]).outcomes[0]
    assert outcome.stats is not None and outcome.stats.skipped == 1
    with_series = {
        r[0]
        for r in tiered.conn.execute(
            "SELECT DISTINCT game_id FROM series_versions WHERE resolution = 'day'"
        )
    }
    assert with_series == set(warm) - {ghost}  # all 20 real games were still stored


# ----------------------------------------------------------------------------- stats and changes


def test_stats_job_stores_details_once_a_day(tiered: Collector, clock: SimClock) -> None:
    _run(tiered, LISTS)
    first = _run(tiered, ["stats"]).outcomes[0]
    assert first.status == "ok" and first.requests > 0
    detail = tiered.conn.execute(
        "SELECT COUNT(*) FROM stat_snapshots WHERE via = 'game' AND visits IS NOT NULL"
    ).fetchone()[0]
    assert detail == first.requests
    with_creator = tiered.conn.execute(
        "SELECT COUNT(*) FROM game_metadata WHERE creator_name IS NOT NULL"
    ).fetchone()[0]
    assert with_creator >= detail
    again = _run(tiered, ["stats"]).outcomes[0]
    assert again.requests == 0  # nothing is stale yet


def test_changes_job_is_idempotent(tiered: Collector) -> None:
    _run(tiered, LISTS)
    first = _run(tiered, ["changes"]).outcomes[0]
    assert first.status == "ok" and first.requests == 6  # one per hot game
    n = tiered.conn.execute("SELECT COUNT(*) FROM change_events").fetchone()[0]
    assert n == 6
    _run(tiered, ["changes"])
    assert tiered.conn.execute("SELECT COUNT(*) FROM change_events").fetchone()[0] == n


# ----------------------------------------------------------------------------- list endpoints


def test_top_pages_do_not_overlap(collector: Collector) -> None:
    a = collector.source.top(offset=0, limit=10)
    b = collector.source.top(offset=10, limit=10)
    assert a.list_kind == b.list_kind == "top"
    assert [e.position for e in a.entries] == list(range(1, 11))
    assert [e.position for e in b.entries] == list(range(11, 21))
    players = [e.players or 0 for e in (*a.entries, *b.entries)]
    assert players == sorted(players, reverse=True)


def test_rising_respects_the_100_player_floor(collector: Collector) -> None:
    snap = collector.source.rising(period="day", direction="rising", min_players=100, limit=50)
    assert snap.list_kind == "rising:day:rising"
    assert snap.entries
    for e in snap.entries:
        assert "change_percent" in e.extra
        assert float(e.extra["recent_average"]) >= 100  # type: ignore[arg-type]
    falling = collector.source.rising(period="week", direction="falling", min_players=100, limit=50)
    assert falling.list_kind == "rising:week:falling"


def test_search_finds_a_game_by_name(collector: Collector, world: World, clock: SimClock) -> None:
    g = next(g for g in world.games if not world.hidden(g, clock.now()))
    word = g.name.split()[1]
    snap = collector.source.search(query=word, limit=50)
    assert snap.list_kind == f"search:{word.lower()}"
    assert g.place_id in {e.game.place_id for e in snap.entries if e.game}


def test_compare_needs_two_to_eight_games(collector: Collector) -> None:
    with pytest.raises(ValueError, match="2 to 8"):
        collector.source.compare([GameRef(place_id=1)], days=5)
