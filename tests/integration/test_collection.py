"""End-to-end collection against the fake vendor: budget, idempotence, crashes, catch-up, gaps.

These are the Phase 1 acceptance tests that need the whole pipeline (scheduler logic, jobs,
adapter, HTTP client, budget, storage) working together. Time is simulated, so "five days of
outage" takes milliseconds.
"""

from __future__ import annotations

import dataclasses
import sqlite3

import pytest

from marketintel.collect.lease import Lease, LeaseHeldError
from marketintel.collect.runner import RunReport, run_collection
from marketintel.config import Settings
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.demo.world import World
from marketintel.timeutil import DAY, HOUR, MINUTE, SimClock, day_start
from marketintel.wiring import Collector, build_collector

LISTS = ["charts", "rising", "top", "tiering"]


def _run(c: Collector, only: list[str] | None = None) -> RunReport:
    return run_collection(
        c.conn, c.ctx, c.budget, only=only, requests_counter=lambda: c.client.requests_sent
    )


def _outcomes(report: RunReport) -> dict[str, str]:
    return {o.job: o.status for o in report.outcomes}


def _count(conn: sqlite3.Connection, sql: str, *params: object) -> int:
    return int(conn.execute(sql, params).fetchone()[0])


def _hot(conn: sqlite3.Connection) -> list[int]:
    return repo.games_in_tier(conn, "hot")


def _discover(c: Collector) -> None:
    """Fill the lists and assign tiers, so the history jobs have games to work on."""
    report = _run(c, LISTS)
    assert set(_outcomes(report).values()) <= {"ok", "partial"}
    assert _hot(c.conn), "the small world should produce hot games"


def test_two_simulated_days_stay_in_budget_and_store_no_invented_data(
    collector: Collector, world: World, clock: SimClock
) -> None:
    per_day: dict[int, int] = {}
    statuses: set[str] = set()
    end = clock.now() + 2 * DAY
    while clock.now() < end:
        report = _run(collector)
        statuses |= set(_outcomes(report).values())
        d = day_start(clock.now())
        per_day[d] = per_day.get(d, 0) + report.requests
        clock.advance(15 * MINUTE)

    ceiling = collector.ctx.provider.ceiling
    assert per_day and max(per_day.values()) <= ceiling
    assert "failed" not in statuses
    assert _count(collector.conn, "SELECT COUNT(*) FROM fetch_log WHERE http_status = 429") == 0

    # Every stored hourly bucket is one the world actually produced (missing ones are absent).
    rows = collector.conn.execute(
        "SELECT g.place_id, v.bucket_start, v.players_avg FROM series_versions v "
        "JOIN games g USING (game_id) WHERE v.resolution = 'hour' AND v.is_current = 1"
    ).fetchall()
    assert len(rows) > 1000
    for place_id, bucket, _avg in rows:
        assert not world.is_missing(world.by_place[place_id], bucket)
    # ...and the world did have missing hours in that range, which we did not fill with zeros.
    hot_place = rows[0][0]
    g = world.by_place[hot_place]
    stored = {b for p, b, _ in rows if p == hot_place}
    lo, hi = min(stored), max(stored)
    missing = {t for t in range(lo, hi, HOUR) if world.is_missing(g, t)}
    assert not (stored & missing)


def test_each_game_is_fetched_once_a_day_and_refetching_never_duplicates(
    collector: Collector, clock: SimClock
) -> None:
    _discover(collector)
    hot = len(_hot(collector.conn))
    first = _run(collector, ["hot_history"]).outcomes[0]
    assert first.requests == hot

    clock.advance(HOUR)  # the job is checked hourly, but nothing is due yet
    again = _run(collector, ["hot_history"]).outcomes[0]
    assert (again.status, again.requests) == ("ok", 0)

    clock.advance(DAY)  # a day later every game is fetched again, with a one-day overlap
    third = _run(collector, ["hot_history"]).outcomes[0]
    assert third.requests == hot
    duplicates = _count(
        collector.conn,
        "SELECT COUNT(*) FROM (SELECT 1 FROM series_versions WHERE is_current = 1"
        " GROUP BY game_id, source, resolution, bucket_start HAVING COUNT(*) > 1)",
    )
    assert duplicates == 0
    confirmed = _count(
        collector.conn, "SELECT COUNT(*) FROM series_versions WHERE last_confirmed_at > ingested_at"
    )
    assert confirmed > 0  # the overlap day was recognised as already stored, not re-inserted


def test_a_newly_followed_game_gets_history_on_the_next_hourly_run(
    settings: Settings, clock: SimClock, world: World, demo_conn: sqlite3.Connection
) -> None:
    small = dataclasses.replace(settings, hot_max=5, warm_max=10)
    c = build_collector(small, clock, "synthetic", conn=demo_conn, world=world)
    try:
        _discover(c)
        _run(c, ["hot_history"])
        cold = repo.games_in_tier(c.conn, "cold")[0]
        with transaction(c.conn):
            repo.watch(c.conn, cold, clock.now())  # watched games are always hot
        clock.advance(HOUR)
        report = _run(c, ["tiering", "hot_history"])
        fetched = report.outcomes[1]
        assert fetched.requests == 1  # only the new game; the others are not due until tomorrow
        assert repo.series_points(c.conn, cold, "synthetic", "hour")
    finally:
        c.close()


def test_a_crash_mid_job_keeps_committed_items_and_the_next_job_still_runs(
    collector: Collector, monkeypatch: pytest.MonkeyPatch
) -> None:
    _discover(collector)
    real = repo.upsert_series
    calls = {"n": 0}

    def flaky(*args: object, **kwargs: object) -> repo.SeriesWriteStats:
        calls["n"] += 1
        if calls["n"] == 4:
            raise RuntimeError("simulated crash while writing")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(repo, "upsert_series", flaky)
    report = _run(collector, ["hot_history", "warm_history"])
    outcomes = _outcomes(report)
    assert outcomes["hot_history"] == "failed"
    assert outcomes["warm_history"] in {"ok", "partial"}  # the next job was not affected

    # The 3 games written before the crash are kept; the crashed write left nothing half-done.
    games_with_hourly = _count(
        collector.conn,
        "SELECT COUNT(DISTINCT game_id) FROM series_versions WHERE resolution = 'hour'",
    )
    assert games_with_hourly == 3
    covered = _count(
        collector.conn, "SELECT COUNT(*) FROM coverage_windows WHERE resolution = 'hour'"
    )
    assert covered == 3  # series and coverage are written in the same transaction

    run = collector.conn.execute(
        "SELECT status, note FROM collection_runs WHERE job = 'hot_history'"
    ).fetchone()
    assert run["status"] == "failed" and "simulated crash" in run["note"]
    assert _count(collector.conn, "SELECT COUNT(*) FROM run_leases") == 0  # lease released
    assert collector.budget.usage().reserved == 0  # every reservation was settled

    # The next hourly run finishes the job: only the games the crash left out are fetched.
    hot = len(_hot(collector.conn))
    resumed = _run(collector, ["hot_history"]).outcomes[0]
    assert (resumed.status, resumed.requests) == ("ok", hot - 3)


def test_an_overlapping_run_is_skipped(collector: Collector, clock: SimClock) -> None:
    other = Lease(collector.conn, "collector", clock, collector.ctx.settings.lease_ttl_seconds)
    other.acquire()
    report = _run(collector)
    assert report.status == "skipped"
    assert collector.client.requests_sent == 0
    other.release()
    assert _run(collector).status == "ran"


def test_five_day_outage_is_caught_up_with_one_request_per_game(
    collector: Collector, world: World, clock: SimClock
) -> None:
    _discover(collector)
    _run(collector, ["hot_history"])
    hot = _hot(collector.conn)
    clock.advance(5 * DAY)  # the PC was off

    before = collector.client.requests_sent
    report = _run(collector, ["hot_history"])
    assert _outcomes(report)["hot_history"] == "ok"
    assert collector.client.requests_sent - before == len(hot)
    assert _count(collector.conn, "SELECT COUNT(*) FROM coverage_gaps") == 0

    # The five missed days are now stored for every hot game (apart from the world's own gaps).
    gid = hot[0]
    place = repo.game_ref(collector.conn, gid).place_id or 0
    g = world.by_place[place]
    pts = {p.bucket_start for p in repo.series_points(collector.conn, gid, "synthetic", "hour")}
    now = clock.now() - clock.now() % HOUR
    expected = {t for t in range(now - 5 * DAY, now - HOUR, HOUR) if not world.is_missing(g, t)}
    assert expected <= pts


def test_outage_longer_than_the_window_records_a_permanent_gap(
    collector: Collector, clock: SimClock
) -> None:
    _discover(collector)
    _run(collector, ["hot_history"])
    hot = _hot(collector.conn)
    clock.advance(40 * DAY)
    report = _run(collector, ["hot_history"])
    assert _outcomes(report)["hot_history"] == "ok"
    gaps = collector.conn.execute(
        "SELECT game_id, gap_from, gap_to FROM coverage_gaps ORDER BY game_id"
    ).fetchall()
    assert [r["game_id"] for r in gaps] == sorted(hot)
    assert all(r["gap_to"] - r["gap_from"] > 9 * DAY for r in gaps)


def test_a_low_ceiling_stops_the_low_priority_jobs_first(
    settings: Settings, clock: SimClock, world: World, demo_conn: sqlite3.Connection
) -> None:
    provider = dataclasses.replace(settings.provider("synthetic"), ceiling=120)
    tight = dataclasses.replace(settings, providers={**settings.providers, "synthetic": provider})
    c = build_collector(tight, clock, "synthetic", conn=demo_conn, world=world)
    try:
        report = _run(c)
        by_job = {o.job: o for o in report.outcomes}
        assert by_job["hot_history"].stats is not None
        assert by_job["hot_history"].stats.stopped_early is None  # history is protected
        search = by_job["search"].stats
        assert search is not None and search.stopped_early is not None
        assert "search" in search.stopped_early
        assert c.budget.usage().effective_used <= 120
    finally:
        c.close()


def test_a_bad_key_stops_the_whole_run(collector: Collector) -> None:
    assert collector.vendor is not None
    collector.vendor.inject("/charts", "401", times=99)
    report = _run(collector)
    assert report.status == "stopped"
    assert [o.job for o in report.outcomes] == ["charts"]
    assert report.message is not None and "unauthorized" in report.message


def test_nothing_due_right_after_a_full_run(collector: Collector, clock: SimClock) -> None:
    assert _run(collector).status == "ran"
    clock.advance(MINUTE)
    assert _run(collector).status == "nothing-due"


def test_a_job_longer_than_the_lease_keeps_the_lease(
    collector: Collector, clock: SimClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each request takes 6 simulated minutes; the job far outlasts the 15-minute lease."""
    _discover(collector)
    real = collector.source.history
    rival = Lease(collector.conn, "collector", clock, collector.ctx.settings.lease_ttl_seconds)
    refused = []

    def slow(*args: object, **kwargs: object) -> object:
        clock.advance(6 * MINUTE)
        try:
            rival.acquire()
            refused.append(False)
        except LeaseHeldError:
            refused.append(True)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(collector.source, "history", slow)
    report = _run(collector, ["hot_history"])
    assert _outcomes(report)["hot_history"] == "ok"
    assert len(refused) > 3 and all(refused)  # the rival never got in


def test_a_lost_lease_stops_the_run_without_touching_the_new_holder(
    collector: Collector, clock: SimClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The PC sleeps mid-run past the lease's time limit and another run takes over."""
    _discover(collector)
    real = collector.source.history
    rival = Lease(collector.conn, "collector", clock, collector.ctx.settings.lease_ttl_seconds)
    calls = {"n": 0}

    def sleepy(*args: object, **kwargs: object) -> object:
        calls["n"] += 1
        if calls["n"] == 2:
            clock.advance(HOUR)  # asleep; the lease expires
            rival.acquire()
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(collector.source, "history", sleepy)
    report = _run(collector, ["hot_history", "warm_history", "stats"])
    assert report.status == "stopped"
    assert report.message is not None and "lost lease" in report.message
    assert [o.job for o in report.outcomes] == ["hot_history"]  # later jobs did not start
    assert calls["n"] == 2  # no request was sent after the lease was lost
    holder = collector.conn.execute("SELECT holder FROM run_leases").fetchone()[0]
    assert holder == rival.holder  # the new run's lease is untouched
    rival.release()
