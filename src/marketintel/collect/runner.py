"""The collector run: take the lease, run the due jobs, record each run.

How it works
------------
``mi collect --due`` (started by Task Scheduler every 15 min) calls :func:`run_collection`:

1. Refuse if the source may not write into this database (demo vs live, see ``db/mode.py``),
.
2. Take the **lease**. If another run holds it, return immediately with ``skipped``.
3. **Sweep orphaned budget reservations** left by a crashed run (they count as used).
4. For each job, in order, that is **due** (its last ok/partial run is older than its interval):

   - insert a ``collection_runs`` row with status ``running``;
   - run the job;
   - mark the row ``ok``, ``partial`` or ``failed`` with its request count.

   The lease is renewed (heartbeat) before every item inside a job, so even a job that runs
   longer than the lease's time limit keeps it.

   A job that raises is marked ``failed`` and the next job still runs. Two errors stop the whole
   run: an ``UnauthorizedError`` (bad key: every later request would fail the same way) and a
   lost lease (the PC slept past the time limit and another run took over: carrying on would
   mean two collectors writing at once).

Because jobs only catch up and never assume they ran on time, missing runs while the PC was off
is harmless. The next run sees the jobs are due, and the history windows fetch everything that
was missed (up to the provider's window).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from marketintel.collect import jobs
from marketintel.collect.lease import Lease, LeaseHeldError
from marketintel.config import Settings
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.db.mode import assert_source_allowed
from marketintel.http.budget import BudgetGuard
from marketintel.sources.base import UnauthorizedError
from marketintel.timeutil import Clock


@dataclass(frozen=True)
class JobSpec:
    name: str
    run: Callable[[jobs.JobContext], jobs.JobStats]


JOBS: tuple[JobSpec, ...] = (
    JobSpec("charts", jobs.job_charts),
    JobSpec("rising", jobs.job_rising),
    JobSpec("top", jobs.job_top),
    JobSpec("tiering", jobs.job_tiering),
    JobSpec("hot_history", jobs.job_hot_history),
    JobSpec("warm_history", jobs.job_warm_history),
    JobSpec("stats", jobs.job_stats),
    JobSpec("changes", jobs.job_changes),
    JobSpec("search", jobs.job_search),
)
JOB_NAMES = tuple(j.name for j in JOBS)

# Run a job a little early rather than skip a cycle because of a few seconds of scheduling jitter.
_DUE_SLACK_SECONDS = 120


@dataclass
class JobOutcome:
    job: str
    status: str
    requests: int
    stats: jobs.JobStats | None = None
    error: str | None = None


@dataclass
class RunReport:
    status: str  # "ran", "skipped" (lease held), "nothing-due", "stopped", "blocked" (paused)
    outcomes: list[JobOutcome] = field(default_factory=list)
    message: str | None = None

    @property
    def requests(self) -> int:
        return sum(o.requests for o in self.outcomes)


def is_due(conn: sqlite3.Connection, job: str, source: str, settings: Settings, now: int) -> bool:
    minutes = settings.schedule_for(source).get(job)
    if minutes is None:
        return False
    last = repo.last_successful_run(conn, job, source)
    return last is None or now - last >= minutes * 60 - _DUE_SLACK_SECONDS


def due_jobs(conn: sqlite3.Connection, source: str, settings: Settings, now: int) -> list[str]:
    return [j.name for j in JOBS if is_due(conn, j.name, source, settings, now)]


def run_collection(
    conn: sqlite3.Connection,
    ctx: jobs.JobContext,
    budget: BudgetGuard,
    *,
    only: list[str] | None = None,
    requests_counter: Callable[[], int] = lambda: 0,
) -> RunReport:
    """Run due jobs (or exactly ``only``) for ``ctx.source``. See the module docstring."""
    source = ctx.source.name
    assert_source_allowed(conn, source)
    clock: Clock = ctx.clock
    lease = Lease(conn, "collector", clock, ctx.settings.lease_ttl_seconds)
    try:
        lease.acquire()
    except LeaseHeldError as exc:
        return RunReport(status="skipped", message=str(exc))

    report = RunReport(status="ran")
    ctx.heartbeat = lease.heartbeat  # renewed before every request-sized item of every job
    try:
        budget.sweep_orphans()
        names = only if only is not None else due_jobs(conn, source, ctx.settings, clock.now())
        if not names:
            report.status = "nothing-due"
            return report
        specs = {j.name: j for j in JOBS}
        for name in names:
            spec = specs.get(name)
            if spec is None:
                raise ValueError(f"unknown job {name!r}; known: {', '.join(JOB_NAMES)}")
            with transaction(conn):
                run_id = repo.start_run(conn, name, source, clock.now())
            ctx.run_id = run_id
            before = requests_counter()
            outcome = JobOutcome(job=name, status="failed", requests=0)
            try:
                stats = spec.run(ctx)
                outcome.stats = stats
                outcome.status = stats.status
            except UnauthorizedError as exc:
                outcome.error = f"unauthorized: {exc}"
                report.status = "stopped"
            except LeaseHeldError as exc:  # another run took over: stop writing immediately
                outcome.error = str(exc)
                report.status = "stopped"
            except Exception as exc:  # one broken job must not stop the others
                outcome.error = f"{type(exc).__name__}: {exc}"[:300]
            finally:
                outcome.requests = requests_counter() - before
                note = outcome.error or (
                    "; ".join(outcome.stats.notes)[:300]
                    if outcome.stats and outcome.stats.notes
                    else (outcome.stats.stopped_early if outcome.stats else None)
                )
                with transaction(conn):
                    repo.finish_run(
                        conn,
                        run_id,
                        status=outcome.status,
                        requests_used=outcome.requests,
                        errors=(outcome.stats.errors if outcome.stats else 1),
                        note=note,
                        now=clock.now(),
                    )
                report.outcomes.append(outcome)
            if report.status == "stopped":
                report.message = outcome.error
                break
    finally:
        ctx.heartbeat = None
        lease.release()  # a no-op if the lease was lost: it never deletes another run's lease
    return report
