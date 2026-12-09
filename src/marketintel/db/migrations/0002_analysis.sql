-- 0002_analysis: Phase 2 tables (trend scores). Everything here is DERIVED from the Phase 1
-- tables and can be rebuilt from them, so none of it is a source of truth.
--
-- * A "score run" is one pass of the trend method over every followed game.
-- * Each run stores the method version and every threshold it used, so an old result can
--   always be traced back to the rules that produced it.
-- * A game with too little data has NULL in the columns that could not be computed, and is
--   simply absent from the categories it does not qualify for. NULL never means 0.

-- Chain-linked index of the whole market (docs/methodology.md section 7.7), rebuilt on each run.
CREATE TABLE market_index (
    source         TEXT    NOT NULL,
    day            INTEGER NOT NULL,           -- 00:00 UTC of the day
    link           REAL,                       -- that day's change among games present on both days;
                                               -- NULL on the first day of a segment (nothing to compare with)
    index_value    REAL    NOT NULL,           -- chained links; each unbroken stretch starts at 100
    segment        INTEGER NOT NULL,           -- a missing day breaks the chain and starts a new segment
    panel_games    INTEGER NOT NULL,           -- games compared (present on both days)
    snapshot_pairs INTEGER NOT NULL,           -- matched same-hour list snapshots used
    computed_at    INTEGER NOT NULL,
    PRIMARY KEY (source, day)
) STRICT;

CREATE TABLE score_runs (
    score_run_id      INTEGER PRIMARY KEY,
    source            TEXT    NOT NULL REFERENCES sources (source),
    method_version    TEXT    NOT NULL,
    params            TEXT    NOT NULL,        -- JSON: every threshold and weight used
    computed_at       INTEGER NOT NULL,        -- also the data cut-off (rows ingested by then)
    anchor_day        INTEGER NOT NULL,        -- start of "day t": windows end here
    games_tracked     INTEGER NOT NULL,        -- every game we know of
    games_with_series INTEGER NOT NULL,        -- games that have a player-count series
    games_scored      INTEGER NOT NULL,        -- games with at least a growth figure or early signal
    index_days        INTEGER NOT NULL         -- days of market index available
) STRICT;
CREATE INDEX ix_score_runs_source ON score_runs (source, computed_at);

-- One row per game per run. Kept for the most recent runs only (old ones are pruned; they can
-- be recomputed with as-known-at queries).
CREATE TABLE game_scores (
    score_run_id    INTEGER NOT NULL REFERENCES score_runs (score_run_id),
    game_id         INTEGER NOT NULL REFERENCES games (game_id),
    basis           TEXT    NOT NULL CHECK (basis IN ('hour', 'day')),
    valid_days      INTEGER NOT NULL,
    recent_mean     REAL,
    baseline_mean   REAL,
    matched_share   REAL,
    growth          REAL,
    growth_relative REAL,
    slope14         REAL,
    up_share        REAL,
    acceleration    REAL,
    slope28         REAL,
    early_signal    REAL,
    momentum        REAL,
    confidence      TEXT    NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    labels          TEXT    NOT NULL,          -- JSON array, e.g. ["spike", "update_bump"]
    components      TEXT    NOT NULL,          -- JSON: every number the method computed
    PRIMARY KEY (score_run_id, game_id)
) STRICT, WITHOUT ROWID;

-- Which games each category listed, in rank order. Kept for every run (it is small), so
-- "was this game on the breakout list three weeks ago?" stays answerable.
CREATE TABLE category_members (
    score_run_id INTEGER NOT NULL REFERENCES score_runs (score_run_id),
    category     TEXT    NOT NULL,
    game_id      INTEGER NOT NULL REFERENCES games (game_id),
    rank         INTEGER NOT NULL,
    score        REAL    NOT NULL,
    basis        TEXT    NOT NULL,
    confidence   TEXT    NOT NULL,
    explanation  TEXT    NOT NULL,             -- JSON list of {text, evidence}
    PRIMARY KEY (score_run_id, category, game_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX ix_members_game ON category_members (game_id, score_run_id);

-- How many games had enough data for each category ("eligible") and how many it listed.
CREATE TABLE category_stats (
    score_run_id INTEGER NOT NULL REFERENCES score_runs (score_run_id),
    category     TEXT    NOT NULL,
    eligible     INTEGER NOT NULL,
    listed       INTEGER NOT NULL,
    PRIMARY KEY (score_run_id, category)
) STRICT, WITHOUT ROWID;
