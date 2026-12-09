"""Collection jobs. Each job is one kind of work, run when due.

How it works
------------
Every job receives a :class:`JobContext` and returns :class:`JobStats`. Each job:

* makes its requests through the source adapter (budget, pacing and retries happen there);
* stores **each response in its own transaction**, so a crash or error part-way keeps
  everything stored so far and loses nothing else;
* treats per-item problems as local:

  - 404 / hidden game: skip it (a 404 on a batch of warm games falls back to one request each).
  - transient or bad response: count an error and move on.
  - budget exhausted or rate limited for the day: stop this job early (status ``partial``).
  - unauthorized: raise, because the whole run should stop.

Jobs, in run order (``runner.JOBS``):

==============  ========  ============================================================
job             priority  what it does
==============  ========  ============================================================
charts          lists     all of the platform's charts in one request
rising          lists     movers: {day, week} x {rising, falling}
top             lists     top 1,000 in 10 pages (also gives visits and favourites)
tiering         none      re-assign hot/warm/cold/dormant (no requests)
hot_history     history   hourly history per hot game that is due, catch-up window
warm_history    history   daily history for due warm games, 8 per /compare call
stats           stats     /games/{id} for hot and warm games not seen in today's lists
changes         changes   latest change event per hot game (weekly)
search          search    keyword sweeps (lowest priority, stops first)
==============  ========  ============================================================

Which jobs run for a source is decided by its schedule (``Settings.schedule_for``).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from marketintel.collect.tiers import assign_tiers
from marketintel.collect.windows import history_window
from marketintel.config import ProviderSettings, Settings
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.sources.base import (
    BadResponseError,
    BudgetExhaustedError,
    DataSource,
    Direction,
    NotFoundError,
    Period,
    RateLimitedError,
    Series,
    TransientError,
)
from marketintel.timeutil import DAY, Clock


@dataclass
class JobContext:
    conn: sqlite3.Connection
    source: DataSource
    settings: Settings
    provider: ProviderSettings
    clock: Clock
    run_id: int | None = None
    # Called before every item so a long job keeps renewing the run lease (set by the runner).
    heartbeat: Callable[[], None] | None = None


@dataclass
class JobStats:
    items: int = 0
    stored: int = 0
    skipped: int = 0
    errors: int = 0
    stopped_early: str | None = None
    rate_limited: bool = False  # stopped because the provider said "too many requests"
    notes: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.stopped_early or self.errors:
            return "partial"
        return "ok"


class _Stop(Exception):
    """Internal: end the job early (budget or daily rate limit)."""


def _guard(stats: JobStats, fn: Callable[[], None]) -> None:
    """Run one item, translating provider errors into stats according to the rules above."""
    stats.items += 1
    try:
        fn()
    except NotFoundError:
        stats.skipped += 1
    except (TransientError, BadResponseError) as exc:
        stats.errors += 1
        if len(stats.notes) < 5:
            stats.notes.append(str(exc)[:160])
    except (BudgetExhaustedError, RateLimitedError) as exc:
        stats.stopped_early = str(exc)[:200]
        stats.rate_limited = isinstance(exc, RateLimitedError)
        raise _Stop from exc


def _run_items(ctx: JobContext, stats: JobStats, items: list[Callable[[], None]]) -> JobStats:
    try:
        for item in items:
            if ctx.heartbeat is not None:
                ctx.heartbeat()  # raises LeaseHeldError if another run took over; the runner stops
            _guard(stats, item)
    except _Stop:
        pass
    return stats


# --------------------------------------------------------------------------- list jobs


def job_charts(ctx: JobContext) -> JobStats:
    stats = JobStats()

    def fetch() -> None:
        snapshots = ctx.source.charts(limit=ctx.settings.charts_limit, run_id=ctx.run_id)
        now = ctx.clock.now()
        with transaction(ctx.conn):
            for snap in snapshots:
                repo.record_list(ctx.conn, snap, source=ctx.source.name, run_id=ctx.run_id, now=now)
                stats.stored += len(snap.entries)

    return _run_items(ctx, stats, [fetch])


def job_rising(ctx: JobContext) -> JobStats:
    stats = JobStats()
    s = ctx.settings

    def make(period: Period, direction: Direction) -> Callable[[], None]:
        def fetch() -> None:
            snap = ctx.source.rising(
                period=period,
                direction=direction,
                min_players=s.rising_min_players,
                limit=s.rising_limit,
                run_id=ctx.run_id,
            )
            with transaction(ctx.conn):
                repo.record_list(
                    ctx.conn, snap, source=ctx.source.name, run_id=ctx.run_id, now=ctx.clock.now()
                )
            stats.stored += len(snap.entries)

        return fetch

    periods: tuple[Period, ...] = ("day", "week")
    directions: tuple[Direction, ...] = ("rising", "falling")
    return _run_items(ctx, stats, [make(p, d) for p in periods for d in directions])


def job_top(ctx: JobContext) -> JobStats:
    stats = JobStats()
    size = ctx.settings.top_page_size

    def make(page: int) -> Callable[[], None]:
        def fetch() -> None:
            snap = ctx.source.top(offset=page * size, limit=size, run_id=ctx.run_id)
            with transaction(ctx.conn):
                repo.record_list(
                    ctx.conn, snap, source=ctx.source.name, run_id=ctx.run_id, now=ctx.clock.now()
                )
            stats.stored += len(snap.entries)
            if len(snap.entries) < size:
                raise _LastPage

        return fetch

    try:
        return _run_items(ctx, stats, [make(p) for p in range(ctx.settings.top_pages)])
    except _LastPage:
        return stats


class _LastPage(Exception):
    pass


def job_search(ctx: JobContext) -> JobStats:
    stats = JobStats()

    def make(q: str) -> Callable[[], None]:
        def fetch() -> None:
            snap = ctx.source.search(query=q, limit=50, run_id=ctx.run_id)
            with transaction(ctx.conn):
                repo.record_list(
                    ctx.conn, snap, source=ctx.source.name, run_id=ctx.run_id, now=ctx.clock.now()
                )
            stats.stored += len(snap.entries)

        return fetch

    return _run_items(ctx, stats, [make(q) for q in ctx.settings.search_keywords])


def job_tiering(ctx: JobContext) -> JobStats:
    result = assign_tiers(ctx.conn, ctx.source.name, ctx.settings, ctx.clock.now())
    stats = JobStats(
        items=result.hot + result.warm + result.cold + result.dormant, stored=result.changed
    )
    stats.notes.append(
        f"hot={result.hot} warm={result.warm} cold={result.cold} "
        f"dormant={result.dormant} changed={result.changed}"
    )
    return stats


# --------------------------------------------------------------------------- history jobs


def _store_series(
    ctx: JobContext, game_id: int, series: Series, days: int, stats: JobStats
) -> None:
    now = ctx.clock.now()
    with transaction(ctx.conn):
        write = repo.upsert_series(ctx.conn, game_id, ctx.source.name, series, now)
        repo.update_coverage(
            ctx.conn,
            game_id,
            ctx.source.name,
            series.resolution,
            fetched_from=series.range_from if series.range_from is not None else now - days * DAY,
            fetched_to=min(series.range_to if series.range_to is not None else now, now),
            vendor_gaps=series.vendor_gaps,
            now=now,
        )
    stats.stored += write.inserted + write.revised


def _window_for(ctx: JobContext, game_id: int, resolution: str) -> int:
    """Days to request for a game; records a permanent gap if the outage outran the window."""
    now = ctx.clock.now()
    cov = repo.get_coverage(ctx.conn, game_id, ctx.source.name, resolution)
    win = history_window(
        cov.covered_to,
        now,
        max_days=ctx.provider.history_window_days,
        overlap_days=ctx.settings.overlap_days,
    )
    if win.gap is not None:
        with transaction(ctx.conn):
            repo.record_gap(
                ctx.conn,
                game_id,
                ctx.source.name,
                resolution,
                win.gap[0],
                win.gap[1],
                "outage longer than the provider's history window",
                now,
            )
    return win.days


def _history_due(ctx: JobContext, tier: str, resolution: str, stats: JobStats) -> list[int]:
    """Games of a tier whose history is due: never fetched, or last tried a refresh period ago.

    The job itself is scheduled hourly, so a game promoted an hour ago does not wait until
    tomorrow, and games skipped by an interrupted run are picked up on the next one. Ten minutes
    of slack stop the daily fetch from drifting an hour later each day.
    """
    cutoff = ctx.clock.now() - ctx.settings.history_refresh_minutes * 60 + 600
    due = repo.games_needing_history(
        ctx.conn, tier, ctx.source.name, resolution, not_tried_since=cutoff
    )
    total = len(repo.games_in_tier(ctx.conn, tier))
    stats.notes.append(f"{len(due)} of {total} {tier} games due")
    return due


def job_hot_history(ctx: JobContext) -> JobStats:
    stats = JobStats()

    def make(game_id: int) -> Callable[[], None]:
        def fetch() -> None:
            days = _window_for(ctx, game_id, "hour")
            ref = repo.game_ref(ctx.conn, game_id)
            try:
                series = ctx.source.history(ref, days=days, resolution="hour", run_id=ctx.run_id)
            except NotFoundError:
                with transaction(ctx.conn):
                    repo.mark_coverage_attempt(
                        ctx.conn, game_id, ctx.source.name, "hour", ctx.clock.now()
                    )
                raise
            _store_series(ctx, game_id, series, days, stats)

        return fetch

    return _run_items(ctx, stats, [make(g) for g in _history_due(ctx, "hot", "hour", stats)])


def job_warm_history(ctx: JobContext) -> JobStats:
    """Daily history for warm games, 8 per request, grouped by how many days each one needs."""
    stats = JobStats()
    plans = sorted(
        ((_window_for(ctx, g, "day"), g) for g in _history_due(ctx, "warm", "day", stats)),
        reverse=True,
    )
    batches = [plans[i : i + 8] for i in range(0, len(plans), 8)]

    def make(batch: list[tuple[int, int]]) -> Callable[[], None]:
        def fetch() -> None:
            days = max(d for d, _ in batch)  # the longest need in the batch covers the others
            refs = {g: repo.game_ref(ctx.conn, g) for _, g in batch}
            if len(batch) == 1:
                only = batch[0][1]
                series_list = [
                    ctx.source.history(refs[only], days=days, resolution="day", run_id=ctx.run_id)
                ]
                by_place = {refs[only].lookup_id: only}
            else:
                by_place = {r.lookup_id: g for g, r in refs.items()}
                try:
                    series_list = ctx.source.compare(
                        list(refs.values()), days=days, run_id=ctx.run_id
                    )
                except NotFoundError:
                    # One unknown or hidden game fails the whole /compare call. Don't lose the
                    # other seven: ask for each game on its own (costs up to 8 requests, once).
                    series_list = []
                    for g, r in refs.items():
                        try:
                            series_list.append(
                                ctx.source.history(
                                    r, days=days, resolution="day", run_id=ctx.run_id
                                )
                            )
                        except NotFoundError:
                            stats.skipped += 1
                            with transaction(ctx.conn):
                                repo.mark_coverage_attempt(
                                    ctx.conn, g, ctx.source.name, "day", ctx.clock.now()
                                )
            for s in series_list:
                match = by_place.get(s.ref.lookup_id)
                if match is None and s.ref.universe_id is not None:
                    match = by_place.get(s.ref.universe_id)
                if match is not None:
                    _store_series(ctx, match, s, days, stats)

        return fetch

    return _run_items(ctx, stats, [make(b) for b in batches])


# --------------------------------------------------------------------------- detail jobs


def job_stats(ctx: JobContext) -> JobStats:
    """Game details for hot/warm games: daily if not in today's lists, otherwise weekly."""
    stats = JobStats()
    now = ctx.clock.now()
    rows = ctx.conn.execute(
        "SELECT g.game_id,"
        " (SELECT MAX(ingested_at) FROM stat_snapshots s WHERE s.game_id = g.game_id"
        "   AND s.source = ? AND s.via = 'game') AS last_detail,"
        " (SELECT MAX(ingested_at) FROM stat_snapshots s WHERE s.game_id = g.game_id"
        "   AND s.source = ?) AS last_any"
        " FROM games g WHERE g.tier IN ('hot', 'warm') ORDER BY g.tier = 'hot' DESC, g.game_id",
        (ctx.source.name, ctx.source.name),
    ).fetchall()
    todo = []
    for r in rows:
        last_detail, last_any = r["last_detail"], r["last_any"]
        stale_any = last_any is None or now - int(last_any) >= DAY - 600
        stale_detail = last_detail is None or now - int(last_detail) >= 7 * DAY - 600
        if stale_any or stale_detail:
            todo.append(int(r["game_id"]))

    def make(game_id: int) -> Callable[[], None]:
        def fetch() -> None:
            details = ctx.source.game(repo.game_ref(ctx.conn, game_id), run_id=ctx.run_id)
            t = ctx.clock.now()
            with transaction(ctx.conn):
                gid = repo.resolve_game(
                    ctx.conn, details.ref, source=ctx.source.name, via="game", now=t
                )
                repo.record_metadata(ctx.conn, gid, ctx.source.name, details, t)
                repo.record_details_snapshot(ctx.conn, gid, ctx.source.name, details, t)
            stats.stored += 1

        return fetch

    return _run_items(ctx, stats, [make(g) for g in todo])


def job_changes(ctx: JobContext) -> JobStats:
    stats = JobStats()

    def make(game_id: int) -> Callable[[], None]:
        def fetch() -> None:
            events = ctx.source.changes(repo.game_ref(ctx.conn, game_id), run_id=ctx.run_id)
            with transaction(ctx.conn):
                stats.stored += repo.record_changes(
                    ctx.conn, game_id, ctx.source.name, events, ctx.clock.now()
                )

        return fetch

    return _run_items(ctx, stats, [make(g) for g in repo.games_in_tier(ctx.conn, "hot")])


# --------------------------------------------------------------------------- request estimates


def estimate_requests(job: str, conn: sqlite3.Connection, settings: Settings) -> int:
    """Upper bound of requests a job would make now (used by ``mi collect --dry-run``)."""

    def tier_count(tier: str) -> int:
        return int(conn.execute("SELECT COUNT(*) FROM games WHERE tier = ?", (tier,)).fetchone()[0])

    return {
        "charts": 1,
        "rising": 4,
        "top": settings.top_pages,
        "tiering": 0,
        "hot_history": tier_count("hot"),
        "warm_history": (tier_count("warm") + 7) // 8,
        "stats": tier_count("hot") + tier_count("warm"),
        "changes": tier_count("hot"),
        "search": len(settings.search_keywords),
    }.get(job, 0)
