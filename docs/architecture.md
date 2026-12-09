# Architecture

This document explains how the code is put together and why. Sections 1 to 7 cover Phase 1
(collection and storage); [section 8](#8-phase-2-trend-analysis-and-the-api) covers Phase 2
(trend analysis, the local API and the dashboard);
[section 9](#9-phase-3-gameplay-tags-notes-and-the-journal) covers Phase 3;
[section 10](#10-phase-4-idea-validation) covers Phase 4, and
[section 11](#11-unusual-player-counts) the check on player counts. It is written to be read
next to the source: every important module has a "How it works" docstring, and each section
below points at the module it describes.

**Scope and honesty notes**

- Phase 1 is the *collection and storage foundation*. Phase 2 adds trend scores, a local REST
  API and a web dashboard on top of it (see the roadmap in the [README](../README.md)).
- **This repository runs on synthetic data only.** Everything described here is exercised
  against the in-process synthetic vendor (fictional games). The CCUCheck adapter is written
  against the provider's published API description, and live collection stays switched off
  until a provider's written permission and an API key are recorded.
- Measured performance is recorded in [performance.md](performance.md), not here.
- Design decisions are recorded as ADRs in [adr/](adr/). Analysis rules for later phases are in
  [methodology.md](methodology.md).

Contents:

1. [Layers and dependency direction](#1-layers-and-dependency-direction)
2. [One `mi collect` run](#2-one-mi-collect-run)
3. [Data model](#3-data-model)
4. [Module walkthrough](#4-module-walkthrough)
5. [Failure modes and what happens](#5-failure-modes-and-what-happens)
6. [What the tests prove](#6-what-the-tests-prove)
7. [Known limits of Phase 1](#7-known-limits-of-phase-1)
8. [Phase 2: trend analysis and the API](#8-phase-2-trend-analysis-and-the-api)
9. [Phase 3: gameplay tags, notes and the journal](#9-phase-3-gameplay-tags-notes-and-the-journal)

---

## 1. Layers and dependency direction

The package is `src/marketintel/`. Each sub-package has one job:

| Layer | Modules | Job |
|---|---|---|
| Foundations | `config.py`, `timeutil.py` | Typed settings; UTC time and the clock abstraction |
| Vocabulary | `sources/base.py` | Provider-neutral data types, the `DataSource` interface, the error types |
| Storage | `db/connection.py`, `db/migrate.py`, `db/mode.py`, `db/repo.py` | SQLite: connections, schema, demo/live separation, all reads and writes |
| Provider access | `http/budget.py`, `http/ratelimit.py`, `http/client.py` | Daily budget, per-minute pacing, retries, request logging |
| Adapters | `sources/ccucheck.py` | Turns one provider's JSON into the neutral types |
| Collection | `collect/lease.py`, `collect/windows.py`, `collect/tiers.py`, `collect/jobs.py`, `collect/runner.py` | What to fetch, when, and in what order |
| Synthetic market | `demo/world.py`, `demo/fake_vendor.py`, `demo/seed.py` | A fictional market and a fake vendor that serves it |
| Composition | `wiring.py` | Builds the object graph; enforces the live-collection gate |
| Operations | `health.py`, `backup.py` | Health report; backups verified by restoring them |
| Analysis (Phase 2) | `analysis/stats.py`, `windows.py`, `market.py`, `features.py`, `categories.py`, `engine.py`, `validate.py`, `params.py` | Trend scores from stored data; see section 8 |
| API (Phase 2) | `api/app.py`, `api/queries.py`, `api/schemas.py` | Local REST API over scores and series; see section 8 |
| Interface | `cli.py` | The `mi` command |

**The rule: dependencies point downwards, and there are no import cycles.** Concretely, as the
code stands:

- `timeutil`, `config` and `sources/base` import nothing else from the project.
- `db/repo` imports only the neutral types from `sources/base`. The database layer knows
  nothing about HTTP, providers or jobs.
- `http` imports `db` (the budget ledger and the fetch log live in SQLite) and the error types
  from `sources/base`.
- `sources/ccucheck` imports `http/client`. It is the only module that knows CCUCheck's JSON.
- `collect` imports `db` and the `DataSource` *interface*. It never imports the CCUCheck
  adapter, so jobs work with any provider. (`collect/runner` also imports `BudgetGuard` so it
  can sweep orphaned reservations at the start of a run.)
- `wiring` is the only place that imports everything and connects it ("composition root").
- `cli`, `health`, `backup` and `demo/seed` sit on top.

Why this matters: a new provider is one new adapter file plus a few lines in `wiring.py`.
Tests can replace the network (a fake transport) and time (a simulated clock) without touching
the code under test, because every collaborator is passed in as an argument.

One deviation from the original plan worth knowing: the plan sketched the layers as
`sources -> collect -> db`. In the code, `sources/base` is at the *bottom* (shared vocabulary)
and `collect` sits above both `db` and the adapter interface.

```mermaid
flowchart TD
    subgraph sg_entry["Interface"]
        n_cli["cli.py<br/>the mi command"]
    end
    subgraph sg_ops["Operations"]
        n_health["health.py"]
        n_backup["backup.py"]
    end
    n_wiring["wiring.py<br/>composition root + live gate"]
    subgraph sg_collect["collect: what to fetch and when"]
        n_runner["runner.py"]
        n_jobs["jobs.py"]
        n_lease["lease.py"]
        n_tiers["tiers.py"]
        n_windows["windows.py"]
    end
    subgraph sg_demo["demo: synthetic market"]
        n_seed["seed.py"]
        n_fake["fake_vendor.py"]
        n_world["world.py"]
    end
    subgraph sg_sources["sources: provider adapters"]
        n_ccu["ccucheck.py"]
        n_base["base.py<br/>neutral types, DataSource, errors"]
    end
    subgraph sg_http["http: talking to a provider safely"]
        n_client["client.py"]
        n_budget["budget.py"]
        n_bucket["ratelimit.py"]
    end
    subgraph sg_db["db: SQLite storage"]
        n_repo["repo.py"]
        n_mode["mode.py"]
        n_migrate["migrate.py"]
        n_conn["connection.py"]
    end
    subgraph sg_found["Foundations (used by every layer)"]
        n_config["config.py"]
        n_time["timeutil.py"]
    end

    n_cli --> n_wiring
    n_cli --> n_runner
    n_cli --> n_health
    n_cli --> n_backup
    n_cli --> n_seed
    n_seed --> n_wiring
    n_seed --> n_runner
    n_wiring --> n_jobs
    n_wiring --> n_ccu
    n_wiring --> n_client
    n_wiring --> n_fake
    n_wiring --> n_mode
    n_fake --> n_world
    n_runner --> n_jobs
    n_runner --> n_lease
    n_runner --> n_budget
    n_runner --> n_mode
    n_jobs --> n_tiers
    n_jobs --> n_windows
    n_jobs --> n_base
    n_jobs --> n_repo
    n_tiers --> n_repo
    n_lease --> n_conn
    n_ccu --> n_client
    n_ccu --> n_base
    n_client --> n_budget
    n_client --> n_bucket
    n_client --> n_repo
    n_budget --> n_conn
    n_repo --> n_base
    n_mode --> n_migrate
    n_mode --> n_conn
    n_health --> n_mode
    n_backup --> n_conn
```

An arrow means "imports / depends on". Arrows to the Foundations box are left out because
nearly every module uses `timeutil` or `config`.

---

## 2. One `mi collect` run

Windows Task Scheduler (or a person) starts `mi collect`. The run is short-lived: it does what
is due and exits. There is no long-running daemon to keep alive.

```mermaid
sequenceDiagram
    autonumber
    participant TS as Task Scheduler or user
    participant CLI as cli + wiring
    participant RUN as collect/runner
    participant JOB as collect/jobs
    participant SRC as sources/ccucheck
    participant API as http/client
    participant BUD as http/budget
    participant TB as http/ratelimit
    participant V as Provider or FakeVendor
    participant DB as SQLite

    TS->>CLI: mi collect
    CLI->>CLI: load settings, check the live gate for real providers
    CLI->>DB: open database, apply migrations, check its mode
    CLI->>RUN: run_collection
    RUN->>DB: is this source allowed in this database mode
    RUN->>DB: acquire lease in BEGIN IMMEDIATE
    alt another live run holds the lease
        RUN-->>CLI: status skipped, nothing was sent
    else lease acquired
        RUN->>BUD: sweep_orphans
        BUD->>DB: expired reserved rows become used
        RUN->>DB: which jobs are due
        loop each due job in a fixed order
            RUN->>DB: insert collection_runs row with status running
            RUN->>JOB: run the job
            loop each request the job needs
                JOB->>SRC: charts, top, history and so on
                SRC->>API: get_json with a priority
                loop up to 4 attempts
                    API->>BUD: reserve one request at this priority
                    BUD->>DB: BEGIN IMMEDIATE, count today, insert reserved row, COMMIT
                    API->>TB: take a token, wait if the bucket is empty
                    API->>V: HTTP GET
                    V-->>API: response, timeout or connection error
                    API->>BUD: settle as used, record RateLimit headers
                    BUD->>DB: update reservation, insert budget observation
                    API->>DB: insert one fetch_log row
                    Note over API: classify the attempt. OK returns, retryable waits and tries again, fatal raises
                end
                API-->>SRC: parsed JSON
                SRC-->>JOB: neutral dataclasses
                JOB->>DB: store this response in its own transaction
            end
            JOB-->>RUN: JobStats
            RUN->>DB: finish the run row as ok, partial or failed
            Note over RUN,DB: the lease is renewed before every item inside a job
        end
        RUN->>DB: release lease
        RUN-->>CLI: RunReport
    end
    CLI-->>TS: printed summary and exit code
```

The same steps in words (see `collect/runner.py`):

1. **Gate.** For a real provider, `wiring.check_live_allowed` refuses unless every condition is
   met (section 4.20). This happens before the database file is even opened.
2. **Mode check.** `assert_source_allowed` refuses if the source does not match the database's
   recorded mode (synthetic into `demo`, vendors into `live`).
3. **Lease.** Take the `collector` lease. If another run holds an unexpired lease, return
   `skipped` at once. Nothing is fetched.
4. **Sweep orphans.** Budget reservations left `reserved` by a crashed run, whose short lease
   has expired, are marked `used`.
5. **Due jobs.** A job is due when its last `ok` or `partial` run is older than its interval
   from `[schedule]` in the settings (with 120 s of slack so scheduler jitter does not skip a
   cycle). `mi collect --job NAME` runs exactly the named jobs instead.
6. **Per job:** insert a `collection_runs` row (`running`), run the job, update the row to
   `ok`, `partial` or `failed` with the number of requests it used. The lease is renewed
   (heartbeat) before every item inside the job, so a long job keeps it.
7. **Per request attempt** (inside the HTTP client): reserve budget, wait for a pacing token,
   send, settle the reservation, record the provider's quota headers, write a `fetch_log` row,
   then classify the result (section 4.9).
8. **Store.** Each response is stored in its own transaction, so a later failure cannot undo
   earlier work, and a failure during a write leaves nothing half-written.
9. **Release** the lease in a `finally` block, so it is released even when a job raises.

Because jobs are "run when due and catch up", missed runs are harmless: a PC that was off for
three days simply has every job due on the next run, and the history jobs ask for a longer
window (section 4.12).

---

## 3. Data model

Storage is a local SQLite file ([ADR 0001](adr/0001-local-first-sqlite.md)). The schema is one
plain-SQL migration: `src/marketintel/db/migrations/0001_init.sql`. All
tables are `STRICT` (SQLite rejects values of the wrong type), and every timestamp is an
`INTEGER` of Unix seconds in UTC.

```mermaid
erDiagram
    games ||--o{ game_sources : "first and last seen per source"
    games ||--o{ game_metadata : "described by"
    games ||--o{ series_versions : "player counts, versioned"
    games ||--o{ coverage_windows : "how far history is covered"
    games ||--o{ coverage_gaps : "periods lost for good"
    games ||--o{ stat_snapshots : "point-in-time counters"
    games |o--o{ list_observations : "position in a list"
    games ||--o{ change_events : "updates"
    games ||--o{ watchlist_items : "watched in"
    watchlists ||--o{ watchlist_items : "contains"
    sources ||--o{ collection_runs : "collected from"
    collection_runs |o--o{ fetch_log : "HTTP attempts"
    collection_runs |o--o{ list_observations : "captured by"

    games {
        INTEGER game_id PK "our own surrogate id"
        INTEGER place_id UK "nullable"
        INTEGER universe_id UK "nullable"
        INTEGER first_discovered_at
        TEXT first_discovered_source
        TEXT first_discovered_via
        TEXT tier "hot, warm, cold or dormant"
        TEXT tier_reason
        INTEGER tier_changed_at
    }
    game_sources {
        INTEGER game_id PK
        TEXT source PK
        INTEGER first_discovered_at
        TEXT first_discovered_via
        INTEGER last_seen_at
    }
    game_metadata {
        INTEGER game_id PK
        TEXT source PK
        INTEGER ingested_at PK
        INTEGER provider_as_of
        TEXT name
        TEXT category
        TEXT creator_name
        TEXT creator_type
        INTEGER created_on_roblox
        INTEGER updated_on_roblox
        INTEGER tracked_since
        TEXT content_hash "a row is added only when this changes"
    }
    series_versions {
        INTEGER game_id PK
        TEXT source PK
        TEXT resolution PK "10min, hour or day"
        INTEGER bucket_start PK "when it happened"
        INTEGER ingested_at PK "when we received this version"
        INTEGER provider_as_of "when the provider says it was true"
        REAL players_avg
        INTEGER players_peak
        INTEGER players_low
        INTEGER last_confirmed_at
        INTEGER is_current "1 for the latest version"
    }
    coverage_windows {
        INTEGER game_id PK
        TEXT source PK
        TEXT resolution PK
        INTEGER covered_from
        INTEGER covered_to
        INTEGER last_success_at
        INTEGER last_attempt_at
        INTEGER last_vendor_gaps
    }
    coverage_gaps {
        INTEGER id PK
        INTEGER game_id FK
        TEXT source
        TEXT resolution
        INTEGER gap_from
        INTEGER gap_to
        TEXT reason
        INTEGER recorded_at
    }
    stat_snapshots {
        INTEGER game_id PK
        TEXT source PK
        INTEGER ingested_at PK
        TEXT via PK "game, or list and its kind"
        INTEGER provider_as_of
        INTEGER players_now
        INTEGER visits
        INTEGER favourites
        INTEGER likes
        INTEGER dislikes
        REAL likes_percent
        INTEGER all_time_peak
        INTEGER all_time_peak_on
    }
    list_observations {
        INTEGER id PK
        INTEGER run_id FK "nullable"
        TEXT source
        TEXT list_kind "for example chart, top, rising, search"
        INTEGER ingested_at
        INTEGER provider_as_of
        INTEGER position
        INTEGER game_id FK "NULL when the provider hides the game"
        INTEGER players
        TEXT extra "JSON of list-specific fields"
    }
    change_events {
        INTEGER game_id PK
        TEXT source PK
        TEXT kind PK
        INTEGER observed_at PK
        INTEGER ingested_at
        TEXT detail
    }
    watchlists {
        INTEGER list_id PK
        TEXT name UK
        INTEGER created_at
    }
    watchlist_items {
        INTEGER list_id PK
        INTEGER game_id PK
        INTEGER added_at
        TEXT note
    }
    sources {
        TEXT source PK
        TEXT kind "synthetic or vendor"
        TEXT description
    }
    collection_runs {
        INTEGER run_id PK
        TEXT job
        TEXT source FK
        INTEGER started_at
        INTEGER finished_at
        TEXT status "running, ok, partial, failed, skipped"
        INTEGER requests_used
        INTEGER errors
        TEXT note
    }
    fetch_log {
        INTEGER id PK
        INTEGER run_id FK "nullable"
        TEXT source
        TEXT endpoint
        TEXT params "never contains the API key"
        INTEGER requested_at
        INTEGER attempt
        INTEGER http_status
        INTEGER ok
        TEXT error
        INTEGER duration_ms
        INTEGER ratelimit_remaining
    }
```

Notes on the diagram: `series_versions.game_id` is a foreign key to `games`, like the other
child tables. In child tables, columns marked `PK` together
form a composite primary key.

Bookkeeping tables not drawn above:

| Table | Purpose |
|---|---|
| `schema_migrations` | Which migrations were applied, with a checksum of each file |
| `db_meta` | Key/value facts about this file: `mode` (`demo` or `live`), `created_at`, and for demo databases the synthetic world's seed, size and anchor |
| `budget_reservations` | One row per request attempt: `reserved`, then `used` or `released` |
| `budget_observations` | What the provider's `RateLimit-*` headers said about our quota |
| `run_leases` | The lease that stops two collector runs overlapping |
| `synthetic_truth` | The pattern each fictional game was generated with (empty in a live database) |
| `backups` | Each backup's path, schema version, row counts and verification result |

### Four rules the schema enforces

**1. Observations are versioned, so the past can be reconstructed.** A player-count bucket is
not overwritten when a provider later corrects it. The old row is kept and a new *version* is
added. This allows the query "what did we know at time T?", which matters for backtesting a
trend score later: a backtest that accidentally uses values that were only known *after* the
decision date looks better than reality (look-ahead bias). Details in section 4.6 and
[ADR 0003](adr/0003-evidence-levels-and-versioned-observations.md).

**2. Four kinds of time are kept apart.**

| Column | Meaning |
|---|---|
| `bucket_start` | When the thing happened (the hour or day a value describes) |
| `provider_as_of` | When the provider says its value was true |
| `ingested_at` | When *we* received it |
| `first_discovered_at` | When we first saw a game, overall (`games`) and per source (`game_sources`) |

Mixing these up is a classic source of wrong conclusions. "This game was already growing when
we found it" needs both `bucket_start` and `first_discovered_at`.

**3. `source` is part of every time-series key.** Series, snapshots, lists, coverage and
metadata all include `source` in their key, so two providers reporting the same game and hour
can never overwrite each other. Their values can later be compared as a data-quality check.

**4. Missing means absent (or NULL), never 0.** A zero is a real observation: nobody was
playing. A missing reading is the absence of an observation. Treating one as the other would
invent crashes and recoveries that never happened. The adapter converts missing fields to
`None`, skips points without a timestamp, and stores only the buckets the provider returned.

---

## 4. Module walkthrough

### 4.1 `config.py`

Loads `config/settings.toml` (committed, no secrets) plus environment variables into frozen
dataclasses, validating as it goes.

- **Why two places?** Tuning values belong in git where changes are reviewable. Secrets must
  never be in git, so the API key comes only from the environment (`MI_CCUCHECK_API_KEY`),
  optionally via a gitignored `.env` file. Real environment variables win over `.env`.
- The key field is declared with `repr=False`, so printing or logging `Settings` cannot leak it.
- Validation happens at start-up: a wrong type or a `ceiling` above `daily_limit` raises
  `ConfigError` immediately rather than failing mid-run.
- `Permission.granted` is true only when `store_long_term` and `derived_analytics` are both
  true **and** `answer_reference` is non-empty (a pointer to the provider's written answer).
- `Settings.db_path(mode)` returns `market.db` for `live` and `demo.db` for anything else, in
  the data directory (default `%LOCALAPPDATA%\MarketIntel`, or `MI_DATA_DIR`).
- Other environment overrides: `MI_BACKUP_DIR`, `MI_CONFIG`.

### 4.2 `timeutil.py`

All time is UTC, stored as integer Unix seconds.

- Integers sort and index well, and cannot carry a wrong time zone
  ([ADR 0006](adr/0006-utc-epoch-time.md)).
- Code never asks the operating system for the time directly. It asks a `Clock`.
  `SystemClock` is the real clock. `SimClock` only moves when told to, and its `sleep`
  advances time instantly. That turns "what happens after a 5-day outage?" into a fast,
  repeatable test.
- `parse_iso` returns `None` for missing or unparseable input: a bad timestamp becomes
  *unknown*, never a made-up value. Naive timestamps are treated as UTC.
- `utc_day` gives the calendar day used for the daily budget (provider quotas are per UTC day).

### 4.3 `db/connection.py`

Opens SQLite with the settings the project relies on and provides explicit transactions.

- **WAL journal** so readers do not block the writer; **foreign keys on** (SQLite's default is
  off); **busy timeout** of 10 s so a second process waits for a lock instead of failing at
  once; **synchronous=NORMAL**, which with WAL may lose the most recent commit on a power cut
  but does not corrupt the file.
- Python's implicit transactions are switched off (`isolation_level=None`). All multi-statement
  writes go through the `transaction()` context manager: commit on success, roll back on any
  exception. Nested use becomes a `SAVEPOINT`.
- `transaction()` uses **`BEGIN IMMEDIATE`** by default. That takes the write lock at the
  start, which is what makes "check, then write" sequences (the budget and the lease) safe
  across processes.

### 4.4 `db/migrate.py`

Numbered plain-SQL files (`NNNN_name.sql`), applied once each, in order.

- `schema_migrations` stores a SHA-256 checksum of each applied file. If an applied file is
  later edited, start-up stops with `MigrationError`. **Applied migrations are immutable: a
  schema change is always a new numbered file.**
- Each file runs inside one transaction and is rolled back completely if any statement fails.
- A migration may rebuild a table (SQLite cannot change a CHECK in place). Dropping a table
  that other rows point at is refused while foreign keys are enforced, so `migrate` switches
  enforcement off while it runs and verifies every link with `PRAGMA foreign_key_check` before
  each commit. This was added after migration 0004 failed on a database that already had score
  runs: every test had used a fresh database, where nothing pointed at the table yet.
- Why not an ORM or a migration framework: the SQL stays visible and teachable, and an
  append-mostly analytics store does not need more
  ([ADR 0004](adr/0004-plain-sql-migrations.md)).

### 4.5 `db/mode.py`

Keeps synthetic and live data strictly apart.

- Every database file records its mode (`demo` or `live`) in `db_meta` when it is created.
  `open_database` raises `ModeError` if a file is opened as the other mode.
- `SOURCE_KINDS` maps each known source to `synthetic` or `vendor`. `assert_source_allowed`
  refuses a synthetic source in a live database, a vendor source in a demo database, and any
  unknown source.
- The two modes also use different file names (`demo.db`, `market.db`). Mixing data would take
  two separate mistakes, and each is caught.

### 4.6 `db/repo.py`

All reads and writes of collected data, as plain SQL inside typed functions. Callers decide
the transaction boundaries.

- **Game identity** (`resolve_game`). Providers identify games by place id, universe id, or
  both. We give each game our own `game_id`, look it up by either id, create it on first sight,
  and fill in the other id when a later response reveals it. Every sighting also updates
  `game_sources` (first discovery and last seen, per source).
- **Versioned series** (`upsert_series`). Given one series response, each bucket ends in
  exactly one of three outcomes:

  | Situation | What is stored | Counted as |
  |---|---|---|
  | Bucket never seen for this game, source and resolution | A new row, `is_current = 1` | `inserted` |
  | Bucket exists with the same values | No new row. `last_confirmed_at` is updated | `confirmed` |
  | Bucket exists with different values | The old row is kept with `is_current = 0`; a new version is inserted with `is_current = 1` | `revised` |

  Re-fetching unchanged data is therefore idempotent (no duplicates), which is what lets every
  history request overlap the previous one safely. (If two responses in the same second disagree
  about a bucket, the later one replaces the earlier one for that instant.)
- **As-known-at queries** (`series_points(..., as_known_at=T)`). Without `as_known_at`, the
  function returns current versions only. With it, the function returns, per bucket, the latest
  version whose `ingested_at <= T`. Buckets first ingested after T are not returned at all.
- **Metadata** (`record_metadata`) is stored only when a hash of its content changes, so a
  rename or a new "updated" date becomes a history row and unchanged data adds nothing.
- **Coverage** (`update_coverage`) only ever grows: `covered_from` takes the minimum and
  `covered_to` the maximum of the old and new values. `record_gap` stores permanent gaps.
- **Lists** (`record_list`) store every position, including entries whose game the provider
  hides (`game_id` is NULL). List positions cannot be back-filled later, so they are kept as
  observed. Any counters a list carries are also stored as a `stat_snapshots` row.
- **Runs and fetch log** (`start_run`, `finish_run`, `log_fetch`) and the watchlist functions.

### 4.7 `http/budget.py`

The daily request budget, as atomic, crash-safe reservations in SQLite.

A provider grants a fixed number of requests per UTC day (CCUCheck's documented free allowance
is 1,000 per account). We keep our own lower **ceiling** (800 by default) and account for
every attempt:

1. **Reserve.** Before an attempt is sent, `reserve(priority)` opens a `BEGIN IMMEDIATE`
   transaction, counts today's `reserved` and `used` rows, and inserts a `reserved` row only if
   there is room. Because `BEGIN IMMEDIATE` holds SQLite's write lock, two processes cannot both
   read "one left" and both take it. The row is committed **before** the request goes out.
2. **Settle.** After the attempt the row becomes `used`. The HTTP client settles every sent
   attempt as `used`, including failures and timeouts, on the cautious assumption that failed
   calls count against the quota. (`released` exists for a caller that reserves and then
   decides not to send.)
3. **Orphans count as used.** If the process dies between 1 and 2, the row stays `reserved`,
   and `reserved` rows are counted as spent. After a crash we can over-count, but never
   under-count. `sweep_orphans` (run at the start of each collection) converts reservations
   whose 5-minute lease has expired to `used`.
4. **Priority fractions.** A request of priority *p* may only be reserved while today's usage
   is below `floor(ceiling x fraction[p])`. With the default fractions, `search` stops at 60 %
   of the ceiling, `changes` at 70 %, `stats` at 80 %, `lists` at 90 %, and `history` may use
   all of it. Low-value work stops first, and the history fetches that prevent gaps keep their
   headroom.
5. **Provider reconciliation.** Each response's `RateLimit-Limit` and `RateLimit-Remaining`
   headers are stored (`observe`). The guard uses whichever is **higher**: our own count, or
   the provider's implied usage (`limit - remaining`). If something else used the same account,
   we see it and slow down. `mi health` reports the drift.

A reservation refuses to run inside another transaction (`_check_independent`). Otherwise a
rollback of the caller's data would also erase the record that a request was sent.

The reasoning behind the ledger and the lease is in
[ADR 0007](adr/0007-request-budget-ledger-and-run-lease.md).

### 4.8 `http/ratelimit.py`

Per-minute pacing with a token bucket: up to `capacity` tokens, refilled at `rate` tokens per
second; each request takes one and waits if none are left.

The subtle part is sizing. In any 60-second window, a token bucket allows up to
`capacity + rate x 60` requests: the stored burst *plus* the refill. A bucket sized naively
(`capacity = limit`, refilling `limit` per minute) can therefore send twice the limit in one
sliding window. The bucket here is sized so that

```
capacity + rate x 60 <= per_minute
```

with `capacity = per_minute / 6` and the remainder as the refill. For a 60-per-minute limit
that is a burst of 10, then 50 per minute. This is slightly slower than the theoretical
maximum, and it does not get throttled, which matters because a throttled attempt still costs
daily budget. A test checks every sliding 60-second window for several limits.

The daily quota is a separate concern (4.7). The two are combined in the client.

### 4.9 `http/client.py`

The one HTTP path every adapter uses. For **each attempt** (first try or retry) `get_json`
reserves budget, waits for a token, sends the request (descriptive User-Agent; API key in an
`Authorization` header, never in the URL), settles the reservation, records the quota headers,
writes a `fetch_log` row, and classifies the result:

| Result of an attempt | Action | Error raised if it ends there |
|---|---|---|
| 2xx with valid JSON | Return the JSON | none |
| 2xx with malformed JSON | Retry with backoff | `BadResponseError` |
| Timeout or connection error | Retry with backoff | `TransientError` |
| 5xx | Retry with backoff | `TransientError` |
| 429 with a `Retry-After` of at most 120 s, not the daily window | Wait `Retry-After`, then retry | `RateLimitedError` |
| 429 for the daily window, or without `Retry-After`, or a wait above 120 s | Stop, no retry | `RateLimitedError` |
| 404 | Stop, no retry (unknown or hidden game) | `NotFoundError` |
| 403 with error code `forbidden` | Stop, no retry (request is outside the plan, for example history beyond the allowed days) | `BadResponseError` |
| 401, or any other 403 | Stop, no retry (bad or missing key) | `UnauthorizedError` |
| Any other 4xx | Stop, no retry (our request is wrong) | `BadResponseError` |

- At most 4 attempts. Backoff is **exponential with full jitter**: a random wait between 0 and
  `min(30 s, 1 s x 2^(attempt-1))`. The randomness stops several clients retrying in step.
- Every retry reserves a new budget slot, so retries can never push usage past the ceiling.
  If the budget is exhausted, `reserve` raises `BudgetExhaustedError` before anything is sent.
- The key is redacted from any error text before it is logged. A test makes a server echo the
  key in an error message and asserts it still appears nowhere in `fetch_log`.
- Network access is an injected `httpx` transport. Tests and the demo plug in the fake vendor,
  so this whole path runs without the internet.

### 4.10 `sources/base.py`

The provider-neutral vocabulary: small frozen dataclasses (`GameRef`, `ListSnapshot`,
`ListEntry`, `GameDetails`, `Series`, `SeriesPoint`, `ChangeEvent`), the `DataSource` protocol
that every adapter implements, and the error hierarchy (`NotFoundError`, `UnauthorizedError`,
`RateLimitedError`, `BudgetExhaustedError`, `TransientError`, `BadResponseError`).

Everything above the adapter sees only these types. A provider's quirks (id formats, field
names, date formats) stay inside its adapter. Missing values are `None`, never 0. Every source sits behind an
adapter so that a second provider, or the synthetic one, can be swapped in without touching
anything above this layer.

### 4.11 `sources/ccucheck.py`

The adapter for CCUCheck's REST API, written from its published documentation.

- One method per endpoint (`charts`, `top`, `rising`, `search`, `game`, `history`, `compare`,
  `changes`), each making one call and converting the `{data, link, as_of}` envelope into
  neutral types. Ids arrive as strings and are converted to integers.
- Each method passes a budget priority: lists (`charts`, `top`, `rising`) use `lists`;
  `history` and `compare` use `history`; `game` uses `stats`; `changes` and `search` use their
  own.
- The response *shape* is checked. If `data` is not the list or object the contract promises,
  the adapter raises `BadResponseError` instead of storing garbage.
- The same adapter class serves the synthetic demo: the fake vendor answers in the same JSON
  shape, and rows are tagged with source `synthetic`. So the parsing code is exercised on every
  test run. **It has not been run against the real CCUCheck service.**

### 4.12 `collect/windows.py`

Catch-up windows: how many days of history to ask for so that nothing slips through.

Providers only accept "the last N days" (30 on CCUCheck's free tier, `history_window_days`).
For each game, source and resolution we remember `covered_to`. The next request asks for

```
days = ceil((now - covered_to) / 1 day) + overlap_days      clamped to 1..max_days
```

- Fetched yesterday: 1 + 1 = 2 days.
- After a 5-day outage: the same single request asks for 6 days. Catching up costs no extra
  requests.
- The overlap (1 day by default) re-reads data we already hold. Versioned storage turns that
  into "confirmed" rather than duplicates, and it picks up late corrections by the provider.
- Never fetched: the full window (a back-fill).
- **Permanent gap.** If the outage is longer than the window, the period between `covered_to`
  and `now - max_days` can no longer be fetched. The function returns it, and the job records
  it in `coverage_gaps`, so the hole is visible instead of silently missing.

`history_window` is a pure function with no I/O, which makes the edge cases (exactly at the
window edge, only the overlap not fitting) easy to test.

### 4.13 `collect/tiers.py`

There are far more games than daily requests, so each game gets a tier that decides how
closely it is followed:

| Tier | Limit (default) | What it gets |
|---|---|---|
| `hot` | 120 | Hourly history, one request per game per day |
| `warm` | 400 | Daily history through `/compare`, 8 games per request |
| `cold` | none | No per-game requests; still seen in lists |
| `dormant` | none | Not seen on any list for 14 days |

How `assign_tiers` chooses, using list observations from the last 48 hours:

1. Watchlisted games are always hot.
2. Remaining hot slots go first to games with an **early signal** (on a `rising` list, or on
   the Up-and-Coming or Top Trending chart), then to the largest games by players.
3. The next `warm_max` games by players become warm.
4. Everything else is cold, or dormant if not seen for `dormant_after_days`.

A newly hot game has no hourly coverage, so the next history job back-fills the full window in
one request. Each tier change stores a human-readable reason. These rules are a deliberately
simple Phase 1 heuristic with config values, not established truths; Phase 2's trend scores
are meant to feed in here.

### 4.14 `collect/jobs.py`

Each job is one kind of work. Jobs in run order, with their budget priority and default
interval from `[schedule]`:

| Job | Priority | Interval | What it does |
|---|---|---|---|
| `charts` | lists | 60 min | Every platform chart in one request |
| `rising` | lists | 4 h | Movers: {day, week} x {rising, falling}, 4 requests |
| `top` | lists | 6 h | Top 1,000 in 10 pages (also carries visits and favourites) |
| `tiering` | none | 60 min | Re-assign tiers. Makes no requests |
| `hot_history` | history | checked every 60 min; each game every 24 h | Hourly history per hot game that is due, with a catch-up window |
| `warm_history` | history | checked every 60 min; each game every 24 h | Daily history for due warm games, 8 per `/compare` request |
| `stats` | stats | 24 h | Game details for hot and warm games with no snapshot in the last day (from a list or a details call), or no details call in the last week |
| `changes` | changes | 7 d | Latest change event per hot game |
| `search` | search | 24 h | One search per configured keyword |

Rules every job follows:

- **Each response is stored in its own transaction** (for `/compare`, each game's series in the
  response gets its own). A series and its coverage update are written together, so they can
  never disagree.
- Per-item problems stay local, through one small helper (`_guard`):

  | Problem | Effect on the job |
  |---|---|
  | `NotFoundError` (404, hidden game) | Skip the item |
  | `TransientError`, `BadResponseError` | Count an error, continue with the next item |
  | `BudgetExhaustedError`, `RateLimitedError` | Stop this job early; status `partial` |
  | `UnauthorizedError` | Not caught: the whole run stops |

- A job's status is `ok` when nothing went wrong, `partial` when it had errors or stopped
  early, and `failed` when it raised an unexpected exception.
- **The history jobs are checked hourly but fetch each game at most once a day**
  (`[history] refresh_minutes`). A game is due when it was never fetched, or was last tried a
  refresh period ago. So a game promoted to hot or warm gets its history on the next hourly
  run instead of waiting for tomorrow, a run that was cut short resumes an hour later, and the
  daily request count stays one per game. An hourly check with nothing due makes no requests.
- `warm_history` sorts games by how many days each needs and batches them in eights, so a
  batch asks for the longest need in the batch. A single leftover game uses the per-game
  history endpoint, because `/compare` needs at least two.
- `estimate_requests` gives the upper bound used by `mi collect --dry-run`.

### 4.15 `collect/lease.py`

Stops two collector runs overlapping (a slow scheduled run and a manual one, for example).
Overlap would mean double-spending the budget and two writers racing.

- **Acquire** runs inside `BEGIN IMMEDIATE`: read the `run_leases` row; if it is free or
  expired, write our holder id and an expiry time. Only one process can hold SQLite's write
  lock, so two can never both win.
- **Heartbeat** pushes the expiry forward before every item inside a job (roughly: before
  every request), so a job that runs longer than the expiry still keeps the lease.
- **Losing the lease** is still possible if the PC sleeps mid-run for longer than the expiry
  and another run takes over. The next heartbeat then raises `LeaseHeldError`.
- **Expiry** handles crashes: a dead process cannot release its lease, but after `ttl_seconds`
  (15 minutes by default) the next run may take it over.
- **Release** deletes the row only if we still hold it.

Why not a lock file: a row in the same SQLite file needs no OS-specific code, expires on its
own after a crash, and is easy to test with a simulated clock.

### 4.16 `collect/runner.py`

Orchestrates a run as described in section 2: mode check, lease, sweep orphans, pick due
jobs, record each job's run row, heartbeat, release.

- A job that raises is recorded as `failed` and **the next job still runs**. The exception is
  `UnauthorizedError`: a bad key would fail every later request the same way, so the run stops
  with status `stopped`. A lost lease (`LeaseHeldError` from a heartbeat) stops the run the
  same way, at once, so two collectors never write at the same time; `release` then does
  nothing, so the new holder's lease is left alone.
- "Due" is decided from the last `ok` or `partial` run. A `failed` job is therefore tried again
  on the next scheduled run, while a `partial` job waits for its normal interval.
- The fixed job order matters: lists first (they discover games), then tiering, then history,
  then the lower-priority detail jobs.

### 4.17 `demo/world.py`

A deterministic, fictional Roblox-like market with ground truth.

- Each game gets a name from word lists (for example "Lava Llama Tycoon"), a place id starting
  at 9,100,000,000 so it cannot be mistaken for a real game, and one of nine patterns: flat,
  breakout, sustained growth, spike, update bump, decline, resurgence, tiny-but-rising, or new
  launch.
- Players at any hour = smooth pattern level x time-of-day cycle x weekend factor x noise.
  The noise comes from a hash of (seed, game, hour), so the same inputs always give the same
  number and any hour can be computed on demand with no stored state.
- About 2 % of hours, and occasionally a whole day, have **no reading** (`None`), like a real
  tracker.
- `hidden()` mimics CCUCheck's rule that games found less than 14 days ago are not visible.
- The planted pattern of every game is the *ground truth* that later phases can score trend
  detection against ([ADR 0005](adr/0005-synthetic-world-and-demo-mode.md)).

### 4.18 `demo/fake_vendor.py`

An `httpx` request handler that answers the same endpoints as CCUCheck's documented API, in
the same JSON shape, from the synthetic world. It also imitates the provider's rules: a daily
quota, a per-minute limit with `Retry-After`, a 403 for history beyond the free window, and
404 for hidden games (`hidden: recent` in charts).

For tests, `inject()` queues faults (500, 503, 429, daily 429, 401, timeout, malformed JSON)
on matching paths, so the client's error handling can be proven without a real server.

It imitates the *documented* behaviour. Where the real service differs from its documentation,
only a live run would show it.

### 4.19 `demo/seed.py`

`mi demo seed` builds `demo.db` by **simulating collection**, not by inserting rows directly:

1. Create a fresh demo database; store the world's seed, size and anchor in `db_meta` and each
   game's pattern in `synthetic_truth`.
2. Start a `SimClock` and, every simulated 15 minutes, run the real collector exactly as Task
   Scheduler would.
3. The collector talks to the fake vendor through the real HTTP client.

So the demo data has passed through the same budget, pacing, retry, versioning and coverage
logic that live data would. The simulation ends at the current hour, so the demo looks recent.

### 4.20 `wiring.py`

The composition root: the one place that knows how the pieces connect. Everything else
receives its collaborators as arguments.

It also enforces the **live-collection gate**. A real provider is only built when **all four**
of these hold:

1. `live_collection_enabled = true` in `config/settings.toml`;
2. the provider's written permission is recorded in `[permissions.<name>]`
   (`store_long_term`, `derived_analytics` and a non-empty `answer_reference`);
3. an API key is present in the environment (never in the settings file);
4. the database is a `live` database (checked again by `db/mode.py` before any write).

`check_live_allowed` additionally refuses any provider that has no adapter yet (today only
`ccucheck` has one). When refused, it lists every missing condition, the CLI exits with code
2, and no database file is created. The synthetic source needs none of this, because it never
leaves the process.

### 4.21 `health.py`

`mi health` is read-only SQL summarised into a report:

- **Jobs:** last status and last success per job; *overdue* means no `ok`/`partial` run within
  twice the job's interval.
- **Budget:** today's used and in-flight requests against the ceiling, and drift from the
  provider's own count.
- **Errors:** failed attempts in the last 24 hours grouped by HTTP status or error type.
- **Coverage:** games per tier; for hot games, hours of hourly data in the 7 days ending
  24 hours ago (the newest day may not have been fetched yet); followed games whose coverage is
  more than 2 days old or missing, excusing games promoted in the last 3 hours; the number of permanent gaps.
- **List gaps:** hours in the last 24 with no chart snapshot.
- **Lease and backups:** a lease left by a crashed run; the last backup and whether it was
  verified by restoring.

Anything needing attention goes into a `Problems` list. `mi health --strict` exits with code 1
when that list is not empty, so the check can be scripted. Phase 1 health is CLI only.

### 4.22 `backup.py`

A backup is only trusted after it has been restored.

- **Create** uses SQLite's online backup API, which copies a consistent snapshot even while the
  collector is writing (copying the file by hand can capture a half-written state). The copy
  goes to `backups/<mode>/` with a JSON manifest recording the schema version and the row count
  of every table, counted from the copy itself.
- **Verify** restores the backup to a temporary file and checks three things: `PRAGMA
  integrity_check` returns `ok`; the schema version equals the manifest's; every table's row
  count equals the manifest's. The result is stored in the `backups` table.
- **Restore** (through the CLI) verifies first and refuses a backup that fails. It refuses to
  overwrite an existing file without `--force`.
- Backups beyond `backup_keep` (14 by default) are pruned, oldest first.

`mi backup create` runs the verify step immediately, so an unverified backup is never the
normal state.

### 4.23 `cli.py`

The `mi` command, built with `argparse`. Commands: `init`, `demo seed`, `collect`, `health`,
`backup create|verify|restore`, `watch add|remove|list`, `game`, and from Phase 2 `analyze`,
`validate` and `serve`.

Exit codes: **0** fine; **1** problems were found or a command failed; **2** refused (live
collection not permitted, a mode mismatch, a settings error, or refusing to overwrite a file).
A refusal means nothing was changed.

`mi game ID --as-of <ISO time>` is the user-facing form of the as-known-at query from 4.6.

---

## 5. Failure modes and what happens

| What goes wrong | What the system does |
|---|---|
| PC is off for hours or days | Nothing runs. On the next run every overdue job is due, and history requests ask for a longer window (one request per game). List snapshots for the missed hours cannot be recovered; `mi health` shows the missing chart hours |
| PC is off longer than the provider's history window | The unrecoverable period is recorded in `coverage_gaps` and counted by `mi health`. The rest is back-filled |
| Process is killed mid-run | Each response already stored stays stored. A write in progress is rolled back by SQLite. The lease expires after its TTL and the next run takes over. Reservations left `reserved` count as used and are swept |
| A job raises an unexpected exception | That job is recorded as `failed` with the error text; the next job runs; the lease is released. The failed job is due again on the next run |
| Two runs start at the same time | One takes the lease. The other returns `skipped` without sending anything |
| Provider returns 5xx, times out, or sends malformed JSON | Retried with backoff up to 4 attempts, each logged and each counted against the budget. If it never succeeds, the item counts as an error and the job continues as `partial` |
| Provider says 429 (per minute) | Wait `Retry-After`, then retry |
| Provider says the daily quota is spent | No retry. The job stops early as `partial`. The provider's "remaining: 0" header is recorded, so our own guard then refuses further requests that day before they are sent |
| Our own ceiling is reached | `reserve` refuses before anything is sent. Low-priority jobs are refused first; history keeps going until the full ceiling |
| Something else uses the same API account | The provider's `RateLimit-Remaining` implies more usage than we counted; the guard uses the higher number, and `mi health` flags a drift above 20 requests |
| API key is wrong or revoked (401/403) | The run stops at once (`stopped`), exit code 1. No point spending budget on requests that will all fail |
| A game is hidden or unknown (404) | The item is skipped. For hot history the attempt time is recorded. A 404 on a `/compare` batch falls back to one request per game in that batch, so one unknown game does not lose the other seven |
| Provider returns an unexpected JSON shape | `BadResponseError`; nothing from that response is stored; counted as an error |
| Provider later corrects a value | The next overlapping fetch stores a new version; the old one is kept for as-known-at queries |
| Someone tries live collection before permission | Refused with a list of the missing conditions; exit code 2; no database file created |
| A synthetic source is pointed at the live database, or the reverse | `ModeError`; exit code 2; nothing written |
| An applied migration file is edited | `MigrationError` at start-up; nothing is changed |
| A backup file is corrupt or does not match its manifest | `mi backup verify` reports it and exits 1; `mi health` lists "last backup FAILED verification"; `mi backup restore` refuses to use it |
| The live database file is lost or corrupted | Restore the newest verified backup with `mi backup restore PATH --to TARGET` |

Two behaviours worth knowing, stated plainly:

- A `partial` job counts as having run, so it is not retried until its next interval. The
  history jobs are the exception in effect: they are checked every hour and pick up whichever
  games are still due.
- The lease is renewed before every item, so job length is not a risk. What can still lose it
  is the PC sleeping mid-run for longer than the lease TTL. The run then stops at its next
  heartbeat (status `stopped`) and the next scheduled run carries on.

---

## 6. What the tests prove

All tests use throwaway SQLite files, `SimClock` and the fake vendor. No test touches the
network, the real data folder or a credential (a fixture removes the key and redirects the data
and backup directories).

| Guarantee | Where |
|---|---|
| Missing buckets are absent; an observed 0 is kept as 0 | `tests/unit/test_storage.py`, `tests/unit/test_http_and_adapter.py`, `tests/integration/test_collection.py` |
| Re-fetching unchanged data creates no duplicates; a changed value adds a version and keeps the old one | `tests/unit/test_storage.py`, `tests/integration/test_collection.py` |
| An as-known-at query sees only what had been ingested by that time | `tests/unit/test_storage.py` |
| Two sources never overwrite each other | `tests/unit/test_storage.py` |
| The ceiling is never exceeded, including with several connections racing for the last slots; low priorities stop first; a crash over-counts safely; the provider's count wins when higher | `tests/unit/test_budget_and_pacing.py` |
| The token bucket never exceeds the limit in any sliding minute | `tests/unit/test_budget_and_pacing.py` |
| 5xx, timeouts and malformed JSON are retried; 429 waits for `Retry-After`; a daily 429 and a 401 are not retried; the key is never logged | `tests/unit/test_http_and_adapter.py` |
| Migrations apply once, detect edits, and roll back fully on failure; STRICT tables reject wrong types; demo and live refuse each other's sources | `tests/unit/test_basics.py` |
| Catch-up windows: daily fetch, 5-day outage in one request, gap beyond the window, the exact edge | `tests/unit/test_basics.py`, `tests/integration/test_collection.py` |
| A crash mid-job keeps committed items and the next job still runs; an overlapping run is skipped; a bad key stops the run | `tests/integration/test_collection.py` |
| Backups round-trip; corruption and manifest mismatches are detected; every live-gate condition is required; the CLI refuses live collection | `tests/integration/test_operations.py` |
| Behaviour at the planned data scale (run separately with `-m perf`) | `tests/perf/test_scale.py`, results in [performance.md](performance.md) |

---

## 7. Known limits of Phase 1

- **No live data has been collected.** The adapter and the fake vendor both follow CCUCheck's
  published documentation. Real behaviour (for example whether failed calls count against the
  quota, or the exact quota reset time) is unconfirmed.
- **New games are invisible for about two weeks** through CCUCheck's free tier, which limits
  early detection. A second provider could fill this behind the same adapter seam.
- **We only see games that appear on lists, charts or searches.** Anything else is outside the
  sample, and later rankings must say "among tracked games".
- **Tier rules are a simple heuristic**, and every threshold in `config/settings.toml` is a
  starting value to be tested, not a finding.
- **One writer at a time.** SQLite with a lease suits one PC running one collector. It is not
  designed for several machines writing at once.

---

## 8. Phase 2: trend analysis and the API

Phase 2 reads what Phase 1 stored and never changes it. Everything it writes is **derived
data**: delete the four score tables and nothing is lost that cannot be recomputed. The method
itself (windows, formulas, categories, validation) is in [methodology.md](methodology.md); this
section is about how the code is arranged. The decisions are ADR
[0008](adr/0008-derived-scores-and-versioned-method.md) and
[0009](adr/0009-local-read-only-api.md).

```mermaid
flowchart TD
    n_cli["cli.py<br/>mi analyze / validate / serve"]
    subgraph sg_api["api: local REST API"]
        n_app["app.py<br/>routes, read-only connections"]
        n_queries["queries.py<br/>SQL to dictionaries"]
        n_schemas["schemas.py<br/>the JSON contract"]
    end
    subgraph sg_analysis["analysis: trend scores"]
        n_validate["validate.py<br/>checks against planted patterns"]
        n_engine["engine.py<br/>load, anchor, score, store"]
        n_categories["categories.py<br/>rules and explanations"]
        n_features["features.py<br/>one record per game"]
        n_market["market.py<br/>chain-linked index"]
        n_windows["windows.py<br/>matched slots, valid days"]
        n_stats["stats.py<br/>pure maths"]
        n_params["params.py<br/>thresholds (hypotheses)"]
    end
    n_repo["db/repo.py"]
    n_world["demo/world.py"]

    n_cli --> n_engine
    n_cli --> n_validate
    n_cli --> n_app
    n_app --> n_queries
    n_app --> n_schemas
    n_queries --> n_engine
    n_queries --> n_windows
    n_queries --> n_repo
    n_validate --> n_engine
    n_validate --> n_world
    n_engine --> n_categories
    n_engine --> n_features
    n_engine --> n_market
    n_engine --> n_repo
    n_categories --> n_features
    n_features --> n_market
    n_features --> n_windows
    n_features --> n_stats
```

The same downward rule holds: `analysis` imports `db` and nothing from `http`, `sources` or
`collect`; `api` imports `analysis` and `db`. `stats`, `windows`, `features` and `categories`
do no database access at all, which is what lets the tests and the validation feed them
hand-made or noise-free series.

### 8.1 One scoring run (`analysis/engine.py`)

`mi analyze` (and `mi collect`, when the last run is more than six hours old) calls
`run_analysis`:

1. **Load** every game that has a series: hourly buckets, the provider's daily points, known
   update times, the newest counters. With `as_known=True` only rows ingested by the given time
   are read, using the versioned series from Phase 1. That is how a score for a past date is
   computed without look-ahead.
2. **Choose the anchor day** (`choose_anchor`): the latest midnight for which most games already
   have the day before it. History is fetched once a day, so yesterday is often incomplete.
3. **Market index** (`market.py`) from top-list snapshots.
4. **Features** (`features.py`): one frozen record per game. Anything that cannot be computed is
   `None`.
5. **Categories** (`categories.py`): each rule picks who is eligible, who qualifies, ranks them,
   and writes an explanation in sentences, each tagged with an evidence level.
6. **Store** in one transaction: a `score_runs` row with the method version and every threshold,
   one `game_scores` row per game, the ranked `category_members`, and `category_stats`.

A demo database is a recording of simulated time, so its "now" is the end of the recording
(`data_now`), not today's date.

### 8.2 New tables (`db/migrations/0002_analysis.sql`)

| Table | Holds | Kept |
|---|---|---|
| `score_runs` | One row per run: method version, all thresholds as JSON, data cut-off, anchor day, counts | Always |
| `game_scores` | One row per game per run: the main numbers as columns, everything else as JSON | The latest 30 runs (bulky, and recomputable) |
| `category_members` | Rank, score and explanation of every listed game | Always (small), so "was it listed three weeks ago?" stays answerable |
| `category_stats` | Eligible and listed counts per category | Always |
| `market_index` | Daily link and chained index value, with a segment number | Rebuilt on each run |

### 8.3 Validation (`analysis/validate.py`)

`mi validate` works only on demo data, because only there are the right answers known. It runs
the rules twice (stored data, and the planted noise-free level) and compares the lists; ranks
games against simple baselines for a known future outcome; and tabulates category against
planted pattern. Results and their limits are in
[methodology.md section 11.5](methodology.md#115-results-on-synthetic-data-2026-12-04).

### 8.4 The API (`api/`)

`mi serve` starts FastAPI on `127.0.0.1:8000`.

- **`schemas.py`** defines every JSON answer as a pydantic model. FastAPI checks each answer
  against its model and publishes the contract at `/api/openapi.json` (browsable at
  `/api/docs`).
- **`queries.py`** holds the SQL. Scores always come from the latest score run.
- **`app.py`** holds the routes. Each request opens its own connection (SQLite connections must
  not cross threads) in **read-only mode**, so a bug in a query cannot change stored data. The
  only writes are watchlist `PUT` and `DELETE`.
- Requests whose `Host` header is not this machine are refused, and only the local development
  page may call the API from another origin.

| Endpoint | Answers |
|---|---|
| `GET /api/meta` | Demo or live, data time, latest score run, category rules and counts |
| `GET /api/overview` | Top five of every category and the market index |
| `GET /api/categories/{key}` | One ranked list with explanations and 14-day sparklines |
| `GET /api/games` | Search by name or id; sort and page through tracked games |
| `GET /api/games/{id}`, `/series` | One game: facts, counters, score components, memberships; its series |
| `GET /api/compare?ids=` | Daily series of up to 8 games on one time axis |
| `GET/PUT/DELETE /api/watchlist` | The watchlist |
| `GET /api/health` | The `mi health` report as JSON |
| `GET /api/export/...` | CSV and Markdown exports, each starting with its source and caveats |

### 8.5 The dashboard (`web/`)

A separate React + TypeScript project that talks only to the API. `npm run build` writes static
files to `web/dist`, and `mi serve` serves them, so in use there is one process and one address.
Details and commands are in [web/README.md](../web/README.md); the design is in
[design.md](design.md); the decision is [ADR 0010](adr/0010-react-dashboard-typed-from-the-contract.md).

```mermaid
flowchart LR
    n_schemas["api/schemas.py<br/>pydantic models"] --> n_openapi["web/openapi.json<br/>exported contract"]
    n_openapi --> n_types["src/api/schema.d.ts<br/>generated types"]
    n_types --> n_client["src/api/client.ts"]
    n_client --> n_pages["pages and components"]
    n_test["pytest: contract test"] -. fails if they differ .-> n_openapi
```

- **Types follow the contract.** The API's OpenAPI document is exported to `web/openapi.json`
  and TypeScript types are generated from it. A Python test compares that file with the live
  API, so changing an answer without regenerating fails CI.
- **One place makes requests** (`src/api/client.ts`), one hook loads data (`lib/useApi.ts`,
  which keeps the previous answer on screen while a new one loads), and one module formats
  numbers (`lib/format.ts`, where unknown is always a dash).
- **Charts** are one component around Apache ECharts, loaded only when a page shows a chart.
  Missing buckets become explicit breaks in the line (`lib/series.ts`).
- **State** is deliberately small: the compare list lives in the browser's local storage, and
  everything else is read from the API each time. There is no client-side cache to go stale.

### 8.6 What the Phase 2 tests prove

| Guarantee | Where |
|---|---|
| Every formula gives the worked examples in the methodology | `tests/unit/test_trend_maths.py` |
| The weekly and daily rhythm alone never produce growth; missing hours drop out of both windows | `tests/unit/test_trend_maths.py`, `tests/unit/test_trend_features.py` |
| Each category lists the shape it is meant for and rejects its look-alikes (a spike is not a breakout, a peak set this week is not a resurgence) | `tests/unit/test_trend_features.py` |
| Too little data gives no number and no listing, never a zero | `tests/unit/test_trend_features.py`, `tests/integration/test_analysis.py` |
| **No look-ahead:** a score for a past date is identical after every later row is deleted | `tests/integration/test_analysis.py` |
| A run stores its method version and thresholds; old per-game rows are pruned, list history is kept | `tests/integration/test_analysis.py` |
| The API's answers match their models; series leave gaps out; exports carry source and caveats; foreign hosts are refused; reads cannot write | `tests/integration/test_api.py` |
| The dashboard's copy of the API contract matches the API | `tests/integration/test_api.py` |
| Unknown values show as a dash; missing days break a line; text from the API is never treated as HTML; the DEMO banner is shown for synthetic data and not for live data; compared games keep their colour when another is removed | `web/src/**/*.test.ts(x)` |

### 8.7 Known limits of Phase 2

- **Synthetic data only.** Nothing here has seen a real game.
- **The ranking score is not a forecast.** On synthetic data its top 20 was no better than
  chance (methodology 11.5).
- **Early signals are weak**: a one-day comparison finds only about a third of what a noise-free
  view would.
- **Freshness.** Windows end on the last day that is complete for most games, which can be the
  day before yesterday.
- **The dashboard must be built once** (`npm run build` in `web/`). Until then the API serves
  a plain text notice at `/`.
- **Light theme only**, and laid out for a desktop-width window.
- **No end-to-end browser tests.** The pages are tested with a fake API; the real pages were
  checked by hand against the demo database.

---

## 9. Phase 3: gameplay tags, notes and the journal

Phase 3 adds what a game *is* and what the owner *thinks*, next to what was measured. The rules
(evidence levels, formulas, the journal's checking) are in
[methodology.md section 14](methodology.md#14-gameplay-tags-demand-per-tag-and-the-journal-phase-3);
the decisions are in [ADR 0011](adr/0011-owner-records-and-ai-outside-the-tool.md).

```mermaid
flowchart TD
    n_tax["config/taxonomy.toml<br/>74 terms, keywords"]
    n_names["names and genres<br/>(collected)"]
    n_pack["AI evidence pack<br/>exported, answered, imported"]
    n_note["play notes"]
    n_tags[("game_tags<br/>suggestions with origin<br/>and evidence level")]
    n_dec[("tag_decisions<br/>the owner's verdicts")]
    n_eff["effective tags"]
    n_run["scoring run"]
    n_demand[("tag_demand<br/>per run")]
    n_pred[("predictions")]
    n_series[("stored series")]

    n_tax --> n_tags
    n_names -->|auto_tag| n_tags
    n_pack -->|proposed only| n_tags
    n_note -->|tagged while playing| n_tags
    n_tags --> n_eff
    n_dec -->|always wins| n_eff
    n_eff --> n_run --> n_demand
    n_series -->|checked when due| n_pred
```

### 9.1 Modules (`src/marketintel/gameplay/`)

| Module | Job |
|---|---|
| `taxonomy.py` | Load and validate the taxonomy file; match keywords as whole words; map provider genres |
| `tagging.py` | `auto_tag` rebuilds the provider and keyword suggestions (idempotent). `decide` records the owner's verdict. `effective_tags` applies the rule: a decision wins; otherwise any non-AI suggestion applies; an AI suggestion alone never does |
| `notes.py` | Play notes, with tags picked while playing |
| `journal.py` | Create a prediction (never backdated), settle due ones against the same weekdays, summarise hit rates for the owner and for the method on the same calls |
| `packs.py` | Build an evidence pack; validate and store an AI's answer as proposals; refuse live data without a recorded permission |
| `analysis/tags.py` | Demand per tag (a pure function over features and tags), stored with each scoring run |

`mi analyze` and `mi collect` now do three things in order: refresh the suggestions, settle
due predictions, run the scoring (which stores demand per tag).

### 9.2 New tables (`db/migrations/0003_gameplay.sql`)

| Table | Holds | Who writes it |
|---|---|---|
| `game_tags` | One row per (game, term, origin) with evidence level, confidence and reason | The tool (provider, keyword, AI) and play notes |
| `tag_decisions` | accepted / rejected per (game, term) | Only the owner |
| `play_sessions` | Dated notes with rating and minutes | Only the owner |
| `predictions` | The call, its baseline, the method's view at the time, and later the outcome | The owner makes it; the tool settles it |
| `tag_demand` | Per scoring run and term: games, players, growth, breadth, concentration, execution | The scoring run (derived) |

### 9.3 What the Phase 3 tests prove

| Guarantee | Where |
|---|---|
| Keywords match whole words; a name that says nothing gets no tag; a broken taxonomy file is explained | `tests/unit/test_gameplay.py` |
| Demand per tag adds players first and reports breadth and concentration; too few games gives no growth, never 0 | `tests/unit/test_gameplay.py` |
| Re-running the suggestions changes nothing, follows renames, and never brings back a rejected tag | `tests/integration/test_gameplay.py` |
| An AI suggestion does not apply until accepted; a bad response is refused or skipped item by item | `tests/integration/test_gameplay.py` |
| Predictions are checked on the right days, are not checked early, and become unresolvable (not dropped) without data | `tests/integration/test_gameplay.py` |
| Live data cannot go into a pack without the `ai_processing` permission | `tests/integration/test_gameplay.py` |
| The API refuses writes that name another site as their origin; rule violations come back as 422 with the reason | `tests/integration/test_api.py` |
| AI-written text is shown as text; unknown demand values sort last; a write's refusal reason reaches the screen | `web/src/pages/pages.test.tsx` |

### 9.4 Known limits of Phase 3

- **Tags are mostly guesses from names**, so demand per tag is a hypothesis about an uncertain
  group. On the demo data it is not validated at all (see methodology 14.4).
- **Tags are not versioned over time.** A scoring run for a past date uses today's tags.
- **Deleting a play note keeps the tags it added.** Reject them if they were wrong.
- **No AI answer has been imported other than hand-written test files.**
- **The journal needs months of use** before its hit rates say anything.

## 10. Phase 4: idea validation

The owner describes a game idea; the tool gathers what it has stored around it and says what it
could not establish. It does not rate the idea
([ADR 0012](adr/0012-ideas-evidence-and-verdicts.md)).

```mermaid
flowchart LR
    I[idea<br/>title, pitch, tags, reference games] --> P[build_pack<br/>read-only]
    T[game_tags + tag_decisions] --> P
    D[tag_demand<br/>latest score run] --> P
    S[game_scores, stat_snapshots] --> P
    N[play_sessions, predictions] --> P
    P --> G[gaps: what is not known]
    P --> V[page / Markdown note]
    P -->|owner decides| R[(idea_reports<br/>pack + verdict + reason,<br/>never edited)]
```

### 10.1 Module (`gameplay/ideas.py`)

| Function | What it does |
|---|---|
| `create`, `update`, `delete`, `set_reference`, `remove_reference` | The owner's record. Fields are checked (`ValueError` with the reason): a title, a pitch, known terms, at most 12 tags |
| `build_pack` | Reads only. Per idea tag: tracked games carrying it, their players, and the tag's stored demand row. A *ladder* of how many games share at least 1, 2, ... all tags. The 15 closest games (most shared tags, then biggest). The reference games. The owner's notes and predictions on any of them. A `gaps` list |
| `save_report` | Stores the pack as JSON with an optional verdict and reasoning. A verdict without a reason is refused |
| `render_markdown` | The pack as a note with front matter. Table cells are escaped, because game names come from outside |

A game's size is its scored three-day mean when there is one (`players_basis = recent_mean`),
otherwise the newest single reading (`latest`), otherwise unknown. Growth without a score is
unknown, never 0.

### 10.2 Tables (`db/migrations/0004_ideas.sql`)

`ideas`, `idea_tags`, `idea_refs` and `idea_reports`. An idea has no status column: its status
is the verdict of its newest report that has one, so a status can never exist without the
evidence it was given on.

### 10.3 API and dashboard

`GET/POST /api/ideas`, `GET/PUT/DELETE /api/ideas/{id}`, `PUT/DELETE
/api/ideas/{id}/references/{game_id}`, `POST /api/ideas/{id}/reports`, and
`GET /api/export/ideas/{id}.md` (today's evidence, or `?report_id=` for exactly what one report
held). Reads use the read-only connection; writes go through the same `writing()` path and
same-origin check as the other owner records. The dashboard has an Ideas list and one page per
idea (`web/src/pages/IdeasPage.tsx`).

### 10.4 What the Phase 4 tests prove

| Claim | Test |
|---|---|
| An idea is checked and tidied; a refused idea leaves nothing behind | `tests/integration/test_ideas.py` |
| The pack's counts equal the effective tags; its demand row is the stored one; the ladder is consistent; building a pack writes nothing | same file |
| Gaps are stated: a tag with no games, no game with all tags, no play notes, no tags at all | same file |
| With no score run, sizes are single readings and growth is unknown, shown as "unknown" | same file |
| A verdict needs a reason; a saved report is unchanged when the idea is edited; the newest verdict is the status | same file |
| A hostile game name cannot break the note's table or add a heading; the note contains no advice wording | same file |
| The routes, their refusals, and the two kinds of export | same file |
| The pages show unknown as a dash, mark guessed tags, give no advice, and send the right requests | `web/src/pages/pages.test.tsx` |
| A migration that rebuilds a table works on a database with rows pointing at it, and one that would leave a dangling link is rolled back | `tests/unit/test_storage.py` |

### 10.5 Known limits of Phase 4

- **The pack is only as good as the tags.** A tag guessed from a game's name can be plainly
  wrong (a driving game can match "Catching" through the word "hunt" in an event banner). The
  pack flags guessed tags; it cannot fix them.
- **No idea score, by decision.** Ideas can be compared only by reading their evidence.
- **Reference games are added by id** on the page; there is no search box inside the form.

## 11. Unusual player counts

A player count is connected clients, not people. `docs/methodology.md` section 16 has the rules
and their limits, and ADR 0013 the reasons; this is where the parts live.

| Part | Where | What it does |
|---|---|---|
| The signs | `analysis/unusual.py` | After the per-game features are computed, `assess` fills in each game's day swing and its count signs, and adds the label `unusual_count`. It runs over the whole list because one sign compares a game with the others |
| The owner's mark | `gameplay/trust.py`, table `count_marks` (migration `0005`) | `distrust` or `trust`, one per game. `set_aside` combines the mark with the flag |
| Totals both ways | `analysis/tags.py`, three new `tag_demand` columns | `players_trusted`, `growth_trusted` and `set_aside_games` next to the unchanged totals |
| Shown to the owner | `api/queries.py` (`count_trust`, `_labels`), `GameplayPanels.tsx` (`CountCard`), `TagsPage.tsx`, `mi count`, `mi tags` | The mark is applied to labels when they are read, so it shows at once; totals follow at the next scoring run |
| Idea evidence | `gameplay/ideas.py` | A gap line when a tag of the idea holds set-aside games |

Stored per game in `game_scores.components`: `swing_ratio`, `swing_days`, `count_signs`,
and `votes_per_1k_visits`. No new per-game table was needed, because a
score row already carries labels and components.

| Checked | Test |
|---|---|
| A daily rhythm is not flagged; a flat count is; small games and short histories are left alone | `tests/unit/test_unusual.py` |
| A planted flat count goes through a scoring run, is set aside, and the owner can overrule it | `tests/integration/test_count_trust.py` |
| The API round trip, and totals stored both ways | `tests/integration/test_api.py` |
| The card and the tag table in the dashboard | `web/src/pages/pages.test.tsx` |
