-- 0003_gameplay: Phase 3 tables (what a game IS, and what the owner thinks of it).
--
-- Two kinds of data live here, and they are kept apart on purpose:
--   * machine suggestions (game_tags rows from the provider's genre, from words in a name, or
--     from an AI pack), each with its origin and evidence level;
--   * the owner's own records (tag_decisions, play_sessions, predictions). Nothing automatic
--     ever overwrites these.

-- Why a term might apply to a game. One row per (game, term, origin), so the same term can be
-- suggested by several sources and each keeps its own reason.
CREATE TABLE game_tags (
    game_id          INTEGER NOT NULL REFERENCES games (game_id),
    term             TEXT    NOT NULL,          -- a key of config/taxonomy.toml
    origin           TEXT    NOT NULL CHECK (origin IN ('vendor', 'keyword', 'play_note', 'ai')),
    evidence         TEXT    NOT NULL CHECK (evidence IN ('observed', 'hypothesis', 'opinion')),
    confidence       TEXT    NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
    reason           TEXT    NOT NULL,          -- e.g. "name contains 'tycoon'"
    taxonomy_version TEXT    NOT NULL,
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL,
    PRIMARY KEY (game_id, term, origin)
) STRICT, WITHOUT ROWID;
CREATE INDEX ix_game_tags_term ON game_tags (term);

-- The owner's verdict on a (game, term). It wins over every suggestion: an accepted term
-- applies even with no suggestion behind it, and a rejected term never comes back by itself.
CREATE TABLE tag_decisions (
    game_id    INTEGER NOT NULL REFERENCES games (game_id),
    term       TEXT    NOT NULL,
    decision   TEXT    NOT NULL CHECK (decision IN ('accepted', 'rejected')),
    decided_at INTEGER NOT NULL,
    PRIMARY KEY (game_id, term)
) STRICT, WITHOUT ROWID;

-- Notes from actually playing a game. Always the owner's opinion.
CREATE TABLE play_sessions (
    session_id INTEGER PRIMARY KEY,
    game_id    INTEGER NOT NULL REFERENCES games (game_id),
    played_at  INTEGER NOT NULL,
    minutes    INTEGER CHECK (minutes IS NULL OR minutes >= 0),
    rating     INTEGER CHECK (rating IS NULL OR rating BETWEEN 1 AND 5),
    notes      TEXT    NOT NULL,
    created_at INTEGER NOT NULL
) STRICT;
CREATE INDEX ix_play_sessions_game ON play_sessions (game_id, played_at);

-- The "Games to Watch" journal: a call made BEFORE the outcome is known, checked automatically
-- when it falls due. made_at is always the moment the row was written; it cannot be backdated.
CREATE TABLE predictions (
    prediction_id    INTEGER PRIMARY KEY,
    game_id          INTEGER NOT NULL REFERENCES games (game_id),
    source           TEXT    NOT NULL,
    made_at          INTEGER NOT NULL,
    horizon_days     INTEGER NOT NULL CHECK (horizon_days > 0 AND horizon_days % 7 = 0),
    baseline_day     INTEGER NOT NULL,          -- the baseline is the 3 complete days before this
    due_day          INTEGER NOT NULL,          -- baseline_day + horizon: same weekdays, later
    expect           TEXT    NOT NULL CHECK (expect IN ('grow', 'hold', 'fall')),
    reasoning        TEXT    NOT NULL,
    baseline_players REAL    NOT NULL,          -- mean of the 3 complete days before baseline_day
    method_snapshot  TEXT    NOT NULL,          -- JSON: what the scores said at that moment
    status           TEXT    NOT NULL DEFAULT 'open'
                             CHECK (status IN ('open', 'checked', 'unresolvable')),
    checked_at       INTEGER,
    outcome_players  REAL,                      -- mean of the 3 complete days before due_day
    outcome_ratio    REAL,                      -- outcome_players / baseline_players
    actual           TEXT CHECK (actual IS NULL OR actual IN ('grow', 'hold', 'fall')),
    correct          INTEGER CHECK (correct IS NULL OR correct IN (0, 1)),
    lesson           TEXT
) STRICT;
CREATE INDEX ix_predictions_status ON predictions (status, due_day);

-- Demand per tag, stored with every score run so that shifts can be followed over time.
-- Derived data (like the other score tables): it can be rebuilt.
CREATE TABLE tag_demand (
    score_run_id           INTEGER NOT NULL REFERENCES score_runs (score_run_id),
    term                   TEXT    NOT NULL,
    games                  INTEGER NOT NULL,   -- tracked games carrying the tag
    scored                 INTEGER NOT NULL,   -- of those, games with a growth figure
    players                REAL,               -- summed recent players of the tagged games
    players_share          REAL,               -- share of all tracked players
    growth                 REAL,               -- damped growth of the summed players (scored games)
    growth_relative        REAL,               -- minus the market's own growth
    growing_share          REAL,               -- share of scored games that are clearly growing
    new_entrants           INTEGER NOT NULL,
    top3_share             REAL,               -- concentration: share held by the 3 biggest
    hhi                    REAL,               -- concentration: sum of squared shares (0 to 1)
    median_likes           REAL,
    median_update_age_days REAL,
    PRIMARY KEY (score_run_id, term)
) STRICT, WITHOUT ROWID;
