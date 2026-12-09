# ADR 0001: Local-first storage in SQLite

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
The tool runs on one PC for one person. One collector process writes (started every 15 minutes
by Windows Task Scheduler) and a few readers look at the data (`mi health` now, a read-only API
later). The data is append-mostly time series. Recurring cost must stay at $0, and as a
portfolio project it should run from a fresh clone with no server to install. The project
folder itself lives inside OneDrive.

## Decision
Use **SQLite** through Python's built-in `sqlite3` module, with these settings
(`db/connection.py`):

- **WAL journal mode**, so readers do not block the writer.
- **STRICT tables**, so a value of the wrong type is rejected instead of silently stored.
- `foreign_keys = ON`, a 10-second `busy_timeout`, and `synchronous = NORMAL`.
- Explicit transactions only (`BEGIN IMMEDIATE` ... `COMMIT`), never Python's implicit ones.

The database file lives **outside OneDrive**, by default in `%LOCALAPPDATA%\MarketIntel\`
(`market.db` for live data, `demo.db` for synthetic data). A sync client copies files while
they are being written and does not understand that the `.db`, `-wal` and `-shm` files belong
together, which can produce a damaged copy.

**Backups** go the other way on purpose. `mi backup create` uses SQLite's online backup API to
write a consistent snapshot into `backups/<mode>/` inside the synced project folder, with a
JSON manifest (schema version, row count per table). `mi backup verify` restores the backup to
a temporary file and checks `PRAGMA integrity_check`, the schema version and every row count.
A backup that has not been restored successfully is not treated as a backup.

## Alternatives considered
- **PostgreSQL.** Real concurrent writers, richer types, the usual choice for a hosted
  service. It needs a server installed, running and backed up, which is work with no benefit
  for a single writer on one machine.
- **DuckDB.** Column storage is faster for large analytical scans. It allows only one
  read-write process at a time, and this design leans on many small transactional writes from
  separate processes (budget reservations, the run lease; see ADR 0007).
- **A cloud database.** Reachable from anywhere, but it adds cost, credentials and a network
  dependency, and it moves provider data to a third party before the providers have answered
  whether we may store it at all (ADR 0002).
- **CSV or Parquet files.** Simple, but no transactions, constraints or indexes.

## Consequences
Good:
- Nothing to operate: one file, one library that ships with Python.
- The same file gives us atomic coordination (budget and lease) for free.
- Tests create a throwaway database in a temporary folder in milliseconds.
- STRICT tables and foreign keys catch bugs at write time.

Bad:
- **One writer at a time.** Fine today; it rules out several collectors or a multi-user service.
- **Not reachable over a network.** A hosted dashboard would need a different store.
- `synchronous = NORMAL` can lose the most recent commits in a power cut (it cannot corrupt
  the file). We accept this because recent data can be re-fetched within the provider's window.
- Few data types: timestamps are integers (ADR 0006) and nested data is JSON text.
- `ALTER TABLE` is limited, so some future migrations must rebuild a table.
- Backups only happen when `mi backup create` runs. Nothing in the collector triggers one.
- The backup in OneDrive is a second copy of provider data held by a cloud service. That must
  fit whatever storage the provider permits.
- Measured speed at the planned scale is recorded in [`../performance.md`](../performance.md),
  with the machine it was measured on. Those figures say nothing about much larger data.

## Revisit when
- More than one process or machine needs to write at the same time.
- The tool is hosted, or a second person needs live access to the data.
- The measurements in `../performance.md` stop meeting their targets as the data grows.
- Analytical queries start to dominate (then consider DuckDB as a read-side engine first).
- A backup fails verification, or a database file is ever found corrupted.
