# ADR 0007: Request budget as a reservation ledger, and a SQLite run lease

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
The free provider tier allows 1,000 requests per account per UTC day and 60 per minute. Going
over means refused requests, and we assume refused and failed calls still count. The collector
is started every 15 minutes by Task Scheduler. It can crash, the PC can sleep mid-run, and a
manual run can start while a scheduled one is working. Two things must never happen: spending
a request we did not account for, and two collectors running at once.

## Decision
**Budget ledger** (`http/budget.py`, table `budget_reservations`): one row per request attempt.
1. **Reserve.** Inside `BEGIN IMMEDIATE`, count today's `reserved` and `used` rows and insert a
   `reserved` row only if there is room. The row is **committed before the request is sent**.
2. **Settle.** After the attempt the row becomes `used` (also for timeouts, since the request
   may have arrived), or `released` if nothing was sent. Each retry reserves again.
3. **Orphans count as used.** A crash between 1 and 2 leaves a `reserved` row, and `reserved`
   rows count as spent. The ledger can over-count after a crash but never under-count.
4. **Our own ceiling** (800) sits below the provider's limit (1,000).
5. **Priority fractions.** A job may reserve only while usage is below `ceiling x fraction`:
   history 1.00, lists 0.90, stats 0.80, changes 0.70, search 0.60. Low-value work stops first.
6. **Reconcile.** The provider's `RateLimit-*` headers are stored in `budget_observations`.
   Usage is the larger of our count and the provider's (`limit - remaining`); `mi health`
   reports the difference.

Per-minute pacing is a separate token bucket (`http/ratelimit.py`).

**Run lease** (`collect/lease.py`, table `run_leases`): the collector takes one row before
doing anything. Acquiring runs inside `BEGIN IMMEDIATE`, so only one process can win. The
lease has a 15-minute expiry that is pushed forward by a **heartbeat** before every item inside a job. A run
that finds a live lease exits as "skipped". A lease left by a crashed run expires and is
taken over. Release deletes the row only if we still hold it.

## Alternatives considered
- **A counter incremented after each response** (the first plan). A crash between sending and
  incrementing under-counts, which is the unsafe direction.
- **Trust only the provider's headers.** We learn the number only by spending a request, and
  it cannot hold back low-priority work.
- **A lock file.** Goes stale after a crash, needs OS-specific locking, and is hard to test.
- **A long-running daemon with its own scheduler.** No overlap by construction, but it must be
  supervised and restarted. Task Scheduler plus catch-up jobs is less to look after.
- **Task Scheduler's "do not start a second instance" setting.** Worth enabling as well, but
  it does not cover manual runs and cannot be tested in CI.

## Consequences
Good:
- Budget errors fall on the safe side, and every request leaves an auditable row.
- Reservations are atomic across connections. A test races several connections for the last
  slots and exactly the ceiling is granted.
- If something else uses the same key, the header reconciliation notices.
- Both mechanisms are tested with a simulated clock, with no extra infrastructure.

Bad:
- **Deliberately pessimistic.** A request that never left the PC still counts as used.
- Several small write transactions per request, and ledger rows are never pruned. Fine at
  this volume; unsuitable for thousands of requests a minute.
- **Fractions are thresholds on total usage, not reserved shares.** Search stops at 60 %, but
  nothing sets requests aside for history. Planned volumes leave ample room; that is a
  property of the schedule, not a guarantee of the mechanism. The plan's separate retry and
  on-demand reserves are not distinct in the code.
- **Reconciliation assumes** the `RateLimit-*` headers describe the daily quota and that the
  quota day is the UTC day. That is true of our fake vendor and unverified on the real API.
- **The lease can still be lost if the PC sleeps mid-run** for longer than the expiry and
  another run takes over. Heartbeats happen before every item inside a job, so job length
  alone is not a risk. A run that lost its lease finds out at its next heartbeat and stops at
  once. One request may already have been in flight; versioned writes (ADR 0003) and the
  atomic budget limit the damage to one duplicated request.

## Revisit when
- A single request with its retries could take longer than the lease expiry.
- The live API shows what the headers really mean, and whether failed calls count.
- A paid tier, several keys, several machines or a daemon change the volume or the model.
