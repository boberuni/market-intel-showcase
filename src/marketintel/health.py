"""``mi health``: is collection working, and how complete is the data?

How it works
------------
Read-only SQL over the collection tables, summarised into a :class:`HealthReport`:

* **jobs**: last run per job, its status, and whether it is overdue (no ok/partial run within
  twice its interval);
* **budget**: today's used/reserved requests vs the ceiling, plus drift from the provider's
  ``RateLimit-Remaining``;
* **errors**: failed fetch attempts in the last 24 h, grouped by HTTP status or error type;
* **coverage**: games per tier; for hot games, hours of hourly history in the last 7 days;
  games whose coverage is stale; permanent gaps;
* **list gaps**: hours in the last 24 h with no chart snapshot (positions can't be back-filled);
* **lease and backups**: a lease stuck from a crashed run; the last backup and whether it was
  verified by restoring it.

``problems`` lists everything that needs attention. ``mi health --strict`` exits non-zero if it is
not empty, so the check can be scripted.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from marketintel.collect.runner import JOB_NAMES
from marketintel.config import Settings
from marketintel.db.migrate import current_version
from marketintel.db.mode import get_mode
from marketintel.timeutil import DAY, HOUR, to_iso, utc_day


@dataclass
class JobHealth:
    job: str
    last_status: str | None
    last_started: int | None
    last_success: int | None
    overdue: bool


@dataclass
class HealthReport:
    mode: str | None
    schema_version: int
    source: str
    now: int
    jobs: list[JobHealth] = field(default_factory=list)
    budget_used: int = 0
    budget_reserved: int = 0
    budget_ceiling: int = 0
    budget_provider_used: int | None = None
    errors_24h: dict[str, int] = field(default_factory=dict)
    fetches_24h: int = 0
    tiers: dict[str, int] = field(default_factory=dict)
    hot_hours_7d: dict[str, int] = field(default_factory=dict)  # bucket label -> games
    stale_coverage: int = 0
    permanent_gaps: int = 0
    chart_hours_missing_24h: int = 0
    lease: str | None = None
    last_backup: str | None = None
    last_backup_verified: bool | None = None
    games_total: int = 0
    series_rows: int = 0
    problems: list[str] = field(default_factory=list)


def _one(conn: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> object:
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def build_report(
    conn: sqlite3.Connection, settings: Settings, source: str, now: int
) -> HealthReport:
    r = HealthReport(
        mode=get_mode(conn), schema_version=current_version(conn), source=source, now=now
    )
    provider = settings.providers.get(source)
    schedule = settings.schedule_for(source)

    for job in JOB_NAMES:
        last = conn.execute(
            "SELECT status, started_at FROM collection_runs WHERE job = ? AND source = ?"
            " ORDER BY started_at DESC, run_id DESC LIMIT 1",
            (job, source),
        ).fetchone()
        ok = _one(
            conn,
            "SELECT MAX(started_at) FROM collection_runs WHERE job = ? AND source = ?"
            " AND status IN ('ok', 'partial')",
            (job, source),
        )
        if job not in schedule and last is None:
            continue  # this source never runs that job
        interval = schedule.get(job, 0) * 60
        overdue = bool(interval) and (ok is None or now - int(str(ok)) > 2 * interval)
        r.jobs.append(
            JobHealth(
                job,
                last["status"] if last else None,
                int(last["started_at"]) if last else None,
                int(str(ok)) if ok is not None else None,
                overdue,
            )
        )
        if overdue:
            r.problems.append(
                f"job {job} is overdue (last success {to_iso(None if ok is None else int(str(ok)))})"
            )
        if last is not None and last["status"] == "failed":
            r.problems.append(f"job {job}: last run failed")

    day = utc_day(now)
    for state, n in conn.execute(
        "SELECT state, COUNT(*) FROM budget_reservations WHERE source = ? AND utc_day = ?"
        " GROUP BY state",
        (source, day),
    ):
        if state == "used":
            r.budget_used = int(n)
        elif state == "reserved":
            r.budget_reserved = int(n)
    obs = conn.execute(
        "SELECT quota_limit, remaining FROM budget_observations WHERE source = ? AND utc_day = ?"
        " ORDER BY observed_at DESC, id DESC LIMIT 1",
        (source, day),
    ).fetchone()
    if obs is not None and obs[0] is not None and obs[1] is not None:
        r.budget_provider_used = int(obs[0]) - int(obs[1])
    if provider:
        r.budget_ceiling = provider.ceiling
        if r.budget_used + r.budget_reserved > provider.ceiling:
            r.problems.append("budget ceiling exceeded today")
        drift = (r.budget_provider_used or 0) - (r.budget_used + r.budget_reserved)
        if r.budget_provider_used is not None and drift > 20:
            r.problems.append(f"provider reports {drift} more requests than we counted today")

    since = now - DAY
    r.fetches_24h = int(
        str(
            _one(
                conn,
                "SELECT COUNT(*) FROM fetch_log WHERE source = ? AND requested_at >= ?",
                (source, since),
            )
            or 0
        )
    )
    for label, n in conn.execute(
        "SELECT COALESCE(CAST(http_status AS TEXT), substr(error, 1, instr(error || ':', ':') - 1)),"
        " COUNT(*) FROM fetch_log WHERE source = ? AND requested_at >= ? AND ok = 0 GROUP BY 1",
        (source, since),
    ):
        r.errors_24h[str(label)] = int(n)
    if r.fetches_24h and sum(r.errors_24h.values()) / r.fetches_24h > 0.1:
        r.problems.append("more than 10% of requests failed in the last 24 h")

    r.tiers = {
        str(t): int(n) for t, n in conn.execute("SELECT tier, COUNT(*) FROM games GROUP BY tier")
    }
    r.games_total = sum(r.tiers.values())
    r.series_rows = int(str(_one(conn, "SELECT COUNT(*) FROM series_versions") or 0))

    # History is fetched once a day per game, so the newest day may legitimately not be here
    # yet. Count the 7 days that end 24 hours ago: those 168 hours should all be present.
    buckets = {"0": 0, "1-83 (<50%)": 0, "84-150": 0, "151+ (>=90%)": 0}
    for (hours,) in conn.execute(
        "SELECT (SELECT COUNT(*) FROM series_versions s WHERE s.game_id = g.game_id"
        "  AND s.source = ? AND s.resolution = 'hour' AND s.is_current = 1"
        "  AND s.bucket_start >= ? AND s.bucket_start < ?) FROM games g WHERE g.tier = 'hot'",
        (source, now - 8 * DAY, now - DAY),
    ):
        h = int(hours)
        key = (
            "0" if h == 0 else "1-83 (<50%)" if h < 84 else "84-150" if h <= 150 else "151+ (>=90%)"
        )
        buckets[key] += 1
    r.hot_hours_7d = buckets

    r.stale_coverage = int(
        str(
            _one(
                conn,
                # LEFT JOIN: a followed game with no history at all is the worst case, so count
                # it. Games promoted in the last 3 hours are excused: the hourly job gets to them.
                "SELECT COUNT(*) FROM games g LEFT JOIN coverage_windows c ON c.game_id = g.game_id"
                " AND c.source = ? AND c.resolution = CASE g.tier WHEN 'hot' THEN 'hour' ELSE 'day' END"
                " WHERE g.tier IN ('hot', 'warm') AND (c.covered_to IS NULL OR c.covered_to < ?)"
                " AND COALESCE(g.tier_changed_at, 0) < ?",
                (source, now - 2 * DAY, now - 3 * HOUR),
            )
            or 0
        )
    )
    if r.stale_coverage:
        r.problems.append(f"{r.stale_coverage} followed games have coverage older than 2 days")
    r.permanent_gaps = int(
        str(_one(conn, "SELECT COUNT(*) FROM coverage_gaps WHERE source = ?", (source,)) or 0)
    )

    chart_hours = {
        int(h)
        for (h,) in conn.execute(
            "SELECT DISTINCT ingested_at / 3600 FROM list_observations WHERE source = ?"
            " AND list_kind LIKE 'chart:%' AND ingested_at >= ?",
            (source, since),
        )
    }
    expected = {(now - k * HOUR) // HOUR for k in range(1, 25)}
    r.chart_hours_missing_24h = len(expected - chart_hours)

    lease = conn.execute(
        "SELECT holder, expires_at FROM run_leases WHERE name = 'collector'"
    ).fetchone()
    if lease is not None:
        state = "active" if int(lease["expires_at"]) > now else "expired (crashed run?)"
        r.lease = f"{lease['holder']} ({state})"

    backup = conn.execute(
        "SELECT path, created_at, verify_ok FROM backups ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if backup is not None:
        r.last_backup = f"{to_iso(int(backup['created_at']))}  {backup['path']}"
        r.last_backup_verified = None if backup["verify_ok"] is None else bool(backup["verify_ok"])
        if now - int(backup["created_at"]) > 2 * DAY:
            r.problems.append("last backup is older than 2 days")
        if backup["verify_ok"] == 0:
            r.problems.append("last backup FAILED verification")
    else:
        r.problems.append("no backup yet (run `mi backup create`)")
    return r


def format_report(r: HealthReport) -> str:
    lines = [
        f"Market Intel health: {to_iso(r.now)}",
        f"  database mode : {r.mode}   schema v{r.schema_version}   source: {r.source}",
        f"  games         : {r.games_total}  tiers {r.tiers}",
        f"  series rows   : {r.series_rows:,}",
        "",
        "Jobs (last status / last success / overdue?)",
    ]
    for j in r.jobs:
        lines.append(
            f"  {j.job:<13} {j.last_status!s:<8} {to_iso(j.last_success):<21}"
            f" {'OVERDUE' if j.overdue else ''}"
        )
    total = r.budget_used + r.budget_reserved
    lines += [
        "",
        f"Budget today   : {total}/{r.budget_ceiling} (used {r.budget_used}, in flight "
        f"{r.budget_reserved}); provider says used: "
        f"{'-' if r.budget_provider_used is None else r.budget_provider_used}",
        f"Requests 24 h  : {r.fetches_24h}   failures by type: {r.errors_24h or 'none'}",
        f"Hot games by hours of hourly data (of 168) in the 7 days ending 24 h ago: {r.hot_hours_7d}",
        f"Stale coverage : {r.stale_coverage} games   permanent gaps: {r.permanent_gaps}",
        f"Chart snapshots missing (hours, last 24 h): {r.chart_hours_missing_24h}/24",
        f"Lease          : {r.lease or 'free'}",
        f"Last backup    : {r.last_backup or 'none'}"
        + (
            ""
            if r.last_backup_verified is None
            else f"  (restore-verified: {'yes' if r.last_backup_verified else 'NO'})"
        ),
        "",
    ]
    if r.problems:
        lines.append("Problems:")
        lines += [f"  ! {p}" for p in r.problems]
    else:
        lines.append("No problems found.")
    return "\n".join(lines)
