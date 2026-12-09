-- 0001_init: Phase 1 schema (collection and storage).
--
-- Conventions
-- * Every timestamp is INTEGER Unix seconds, UTC.
-- * STRICT tables: SQLite rejects values of the wrong type instead of silently storing them.
-- * Missing data is a missing row or NULL, never 0.
-- * Every time-series key includes `source`, so two providers can never overwrite each other.
-- * Four kinds of time are kept apart:
--     bucket_start         when the thing happened (the hour/day a CCU value describes)
--     provider_as_of       when the provider says its value was true
--     ingested_at          when WE received it
--     first_discovered_at  when we first saw a game (overall, and per source)

-- Key/value facts about this database file. `mode` (demo|live) is written once at creation.
CREATE TABLE db_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

CREATE TABLE sources (
    source      TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('synthetic', 'vendor')),
    description TEXT
) STRICT;

-- One row per job execution.
CREATE TABLE collection_runs (
    run_id        INTEGER PRIMARY KEY,
    job           TEXT    NOT NULL,
    source        TEXT    NOT NULL REFERENCES sources (source),
    started_at    INTEGER NOT NULL,
    finished_at   INTEGER,
    status        TEXT    NOT NULL CHECK (status IN ('running', 'ok', 'partial', 'failed', 'skipped')),
    requests_used INTEGER NOT NULL DEFAULT 0,
    errors        INTEGER NOT NULL DEFAULT 0,
    note          TEXT
) STRICT;
CREATE INDEX ix_runs_job_started ON collection_runs (job, source, started_at);

-- One row per HTTP attempt (retries included). Never contains secrets.
CREATE TABLE fetch_log (
    id                  INTEGER PRIMARY KEY,
    run_id              INTEGER REFERENCES collection_runs (run_id),
    source              TEXT    NOT NULL,
    endpoint            TEXT    NOT NULL,
    params              TEXT    NOT NULL,
    requested_at        INTEGER NOT NULL,
    attempt             INTEGER NOT NULL,
    http_status         INTEGER,
    ok                  INTEGER NOT NULL CHECK (ok IN (0, 1)),
    error               TEXT,
    duration_ms         INTEGER,
    ratelimit_remaining INTEGER
) STRICT;
CREATE INDEX ix_fetch_requested ON fetch_log (requested_at);
CREATE INDEX ix_fetch_run ON fetch_log (run_id);

-- Request budget. Each request first RESERVES a row (committed before the request is sent),
-- then settles it. Today's usage = reserved + used rows, so a crash between "reserve" and
-- "settle" can only over-count (safe), never under-count.
CREATE TABLE budget_reservations (
    id               INTEGER PRIMARY KEY,
    source           TEXT    NOT NULL,
    utc_day          TEXT    NOT NULL,
    priority         TEXT    NOT NULL,
    reserved_at      INTEGER NOT NULL,
    lease_expires_at INTEGER NOT NULL,
    state            TEXT    NOT NULL CHECK (state IN ('reserved', 'used', 'released')),
    settled_at       INTEGER
) STRICT;
CREATE INDEX ix_budget_day ON budget_reservations (source, utc_day, state);

-- What the provider itself reported about our quota (RateLimit-* headers), for reconciliation.
CREATE TABLE budget_observations (
    id          INTEGER PRIMARY KEY,
    source      TEXT    NOT NULL,
    observed_at INTEGER NOT NULL,
    utc_day     TEXT    NOT NULL,
    quota_limit INTEGER,
    remaining   INTEGER,
    reset_in_s  INTEGER
) STRICT;
CREATE INDEX ix_budget_obs ON budget_observations (source, utc_day, observed_at);

-- Prevents two collector processes running at once (see collect/lease.py).
CREATE TABLE run_leases (
    name         TEXT PRIMARY KEY,
    holder       TEXT    NOT NULL,
    acquired_at  INTEGER NOT NULL,
    heartbeat_at INTEGER NOT NULL,
    expires_at   INTEGER NOT NULL
) STRICT;

-- Our own surrogate id per game. Vendors identify games differently (place id vs universe id),
-- so neither id is the primary key; both are stored and kept unique.
CREATE TABLE games (
    game_id                 INTEGER PRIMARY KEY,
    place_id                INTEGER UNIQUE,
    universe_id             INTEGER UNIQUE,
    first_discovered_at     INTEGER NOT NULL,
    first_discovered_source TEXT    NOT NULL,
    first_discovered_via    TEXT    NOT NULL,
    tier                    TEXT    NOT NULL DEFAULT 'cold'
                                    CHECK (tier IN ('hot', 'warm', 'cold', 'dormant')),
    tier_reason             TEXT,
    tier_changed_at         INTEGER,
    CHECK (place_id IS NOT NULL OR universe_id IS NOT NULL)
) STRICT;
CREATE INDEX ix_games_tier ON games (tier);

-- First and last time each source told us about a game.
CREATE TABLE game_sources (
    game_id             INTEGER NOT NULL REFERENCES games (game_id),
    source              TEXT    NOT NULL,
    first_discovered_at INTEGER NOT NULL,
    first_discovered_via TEXT   NOT NULL,
    last_seen_at        INTEGER NOT NULL,
    PRIMARY KEY (game_id, source)
) STRICT;

-- Descriptive facts. A new row only when something changed (renames, genre changes, updates).
CREATE TABLE game_metadata (
    game_id           INTEGER NOT NULL REFERENCES games (game_id),
    source            TEXT    NOT NULL,
    ingested_at       INTEGER NOT NULL,
    provider_as_of    INTEGER,
    name              TEXT,
    category          TEXT,
    creator_name      TEXT,
    creator_type      TEXT,
    created_on_roblox INTEGER,
    updated_on_roblox INTEGER,
    tracked_since     INTEGER,
    content_hash      TEXT    NOT NULL,
    PRIMARY KEY (game_id, source, ingested_at)
) STRICT;

-- Player-count time series, VERSIONED. Re-fetching an unchanged bucket only bumps
-- last_confirmed_at; a changed value inserts a new version (the old one is kept, is_current=0).
-- "What did we know at time T?" = latest version with ingested_at <= T.
CREATE TABLE series_versions (
    game_id           INTEGER NOT NULL REFERENCES games (game_id),
    source            TEXT    NOT NULL,
    resolution        TEXT    NOT NULL CHECK (resolution IN ('10min', 'hour', 'day')),
    bucket_start      INTEGER NOT NULL,
    ingested_at       INTEGER NOT NULL,
    provider_as_of    INTEGER,
    players_avg       REAL,
    players_peak      INTEGER,
    players_low       INTEGER,
    last_confirmed_at INTEGER NOT NULL,
    is_current        INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0, 1)),
    PRIMARY KEY (game_id, source, resolution, bucket_start, ingested_at)
) STRICT, WITHOUT ROWID;
-- No secondary index on purpose. The primary key already serves every query we run:
--   * one game's series (current or as-known-at): a range scan on the key prefix;
--   * "recent buckets for all games": one short range scan per game (join from `games`);
--   * whole-table daily aggregation: a single sequential scan.
-- An index on (source, resolution, bucket_start) was measured and removed: each game's rows land
-- all over such an index, which made bulk loading about 15x slower, and the aggregation was
-- slower through it than through a plain scan (see docs/performance.md).

-- How far each game's series is covered, per source and resolution. Drives catch-up windows.
CREATE TABLE coverage_windows (
    game_id          INTEGER NOT NULL REFERENCES games (game_id),
    source           TEXT    NOT NULL,
    resolution       TEXT    NOT NULL,
    covered_from     INTEGER,
    covered_to       INTEGER,
    last_success_at  INTEGER,
    last_attempt_at  INTEGER,
    last_vendor_gaps INTEGER,
    PRIMARY KEY (game_id, source, resolution)
) STRICT;

-- Periods we can never recover (outage longer than the provider's history window).
CREATE TABLE coverage_gaps (
    id          INTEGER PRIMARY KEY,
    game_id     INTEGER NOT NULL REFERENCES games (game_id),
    source      TEXT    NOT NULL,
    resolution  TEXT    NOT NULL,
    gap_from    INTEGER NOT NULL,
    gap_to      INTEGER NOT NULL,
    reason      TEXT    NOT NULL,
    recorded_at INTEGER NOT NULL,
    UNIQUE (game_id, source, resolution, gap_from)
) STRICT;

-- Point-in-time counters (visits, favourites, likes...). Insert-only.
CREATE TABLE stat_snapshots (
    game_id          INTEGER NOT NULL REFERENCES games (game_id),
    source           TEXT    NOT NULL,
    ingested_at      INTEGER NOT NULL,
    provider_as_of   INTEGER,
    via              TEXT    NOT NULL,
    players_now      INTEGER,
    visits           INTEGER,
    favourites       INTEGER,
    likes            INTEGER,
    dislikes         INTEGER,
    likes_percent    REAL,
    all_time_peak    INTEGER,
    all_time_peak_on INTEGER,
    PRIMARY KEY (game_id, source, ingested_at, via)
) STRICT;

-- Positions in lists: charts, top, rising, search results. Can't be back-filled.
CREATE TABLE list_observations (
    id             INTEGER PRIMARY KEY,
    run_id         INTEGER REFERENCES collection_runs (run_id),
    source         TEXT    NOT NULL,
    list_kind      TEXT    NOT NULL,
    ingested_at    INTEGER NOT NULL,
    provider_as_of INTEGER,
    position       INTEGER NOT NULL,
    game_id        INTEGER REFERENCES games (game_id),
    players        INTEGER,
    extra          TEXT,
    UNIQUE (source, list_kind, ingested_at, position)
) STRICT;
CREATE INDEX ix_lists_kind_time ON list_observations (list_kind, ingested_at);
CREATE INDEX ix_lists_game_time ON list_observations (game_id, ingested_at);

CREATE TABLE change_events (
    game_id     INTEGER NOT NULL REFERENCES games (game_id),
    source      TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    observed_at INTEGER NOT NULL,
    ingested_at INTEGER NOT NULL,
    detail      TEXT,
    PRIMARY KEY (game_id, source, kind, observed_at)
) STRICT;

CREATE TABLE watchlists (
    list_id    INTEGER PRIMARY KEY,
    name       TEXT    NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
) STRICT;

CREATE TABLE watchlist_items (
    list_id  INTEGER NOT NULL REFERENCES watchlists (list_id),
    game_id  INTEGER NOT NULL REFERENCES games (game_id),
    added_at INTEGER NOT NULL,
    note     TEXT,
    PRIMARY KEY (list_id, game_id)
) STRICT;

-- Ground truth for SYNTHETIC games only (the pattern each fake game was generated with).
-- Lets later phases measure whether trend detection finds what was planted. Empty in live DBs.
CREATE TABLE synthetic_truth (
    place_id INTEGER PRIMARY KEY,
    name     TEXT NOT NULL,
    pattern  TEXT NOT NULL,
    params   TEXT NOT NULL
) STRICT;

-- Backup bookkeeping (verify step compares against these counts).
CREATE TABLE backups (
    id          INTEGER PRIMARY KEY,
    path        TEXT    NOT NULL,
    created_at  INTEGER NOT NULL,
    schema_ver  INTEGER NOT NULL,
    row_counts  TEXT    NOT NULL,
    verified_at INTEGER,
    verify_ok   INTEGER
) STRICT;
