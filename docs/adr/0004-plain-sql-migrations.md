# ADR 0004: Plain SQL migrations with checksums and typed repository functions; no ORM

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
The schema will grow in every phase, so there must be a controlled way to change it. The owner
is learning SQL and this is a portfolio project, so the SQL should be easy to find and read.
The store is SQLite (ADR 0001) and uses SQLite-specific features: STRICT tables and `WITHOUT
ROWID`. The code is type-checked with `mypy --strict`.

## Decision
**Migrations** (`db/migrate.py`):
- Each change is a file `db/migrations/NNNN_name.sql`, shipped inside the package.
- `schema_migrations` records the version, file name, a SHA-256 checksum and when it ran.
- An applied migration must never change. If a file's checksum differs from the recorded one,
  the program stops with an error instead of running with a schema it cannot trust.
- Each file runs inside one transaction together with its bookkeeping row. A migration that
  fails part-way is rolled back completely.
- Migrations only go forward. There are no "down" scripts.
- `open_database` applies pending migrations every time a database is opened.

**Data access** (`db/repo.py`): every read and write is a small function with type hints that
runs parameterised SQL and returns plain values or dataclasses. Callers wrap the functions in
an explicit `transaction()`, so one provider response is stored completely or not at all.

## Alternatives considered
- **SQLAlchemy ORM with Alembic.** The industry default. It gives generated migrations,
  portability between databases and less hand-written mapping. It also hides the SQL, adds a
  large dependency, slows bulk time-series writes unless you bypass it, and the SQLite-specific
  DDL would be written by hand anyway.
- **SQLAlchemy Core (no ORM).** A reasonable middle path; still an extra layer to learn for
  queries that are short in plain SQL.
- **`PRAGMA user_version` with no checksums.** Simpler, but an edited migration goes unnoticed.
- **Create tables if missing, no migrations.** Fine for a first version; no way to change a
  table that already holds data.

## Consequences
Good:
- The SQL is visible, searchable and teachable. What runs is exactly what is written.
- Any SQLite feature can be used directly.
- Two runtime dependencies in total (`httpx`, `python-dotenv`).
- An edited migration is detected, and a failed one leaves no trace. Both are tested.

Bad:
- **No down migrations.** Undoing a schema change means restoring a backup (ADR 0001). There
  is no automatic backup before a migration runs.
- **SQL strings are not type-checked.** A misspelled column is found by a test, not by mypy.
- Rows are mapped to dataclasses by hand, which is repetitive and can drift from the schema.
- The SQL is SQLite-specific. Moving to PostgreSQL would mean rewriting the migrations and
  reviewing every repository function.
- The checksum covers the whole file text, so even fixing a comment in an applied migration
  counts as a change. The fix is always a new migration.
- The runner builds its bookkeeping statement with string formatting, because
  `executescript` cannot take parameters. The values are internal (an integer, a file name
  matched by a strict pattern, a hex digest), not user input, but the pattern should not be
  copied elsewhere.
- Version numbers are assigned by hand, so two people adding migrations at once would collide.

## Revisit when
- The database moves off SQLite (see ADR 0001).
- Later phases add enough tables and joins that hand-written mapping causes real bugs.
- We need to roll a schema change back without restoring a backup.
- More than one person changes the schema at the same time.
