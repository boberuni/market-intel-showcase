-- 0004_ideas: Phase 4 tables (game ideas, and the evidence they were judged on).
--
-- Everything here is the owner's own record. Nothing automatic writes to these tables.

-- A game idea, in the owner's words.
CREATE TABLE ideas (
    idea_id    INTEGER PRIMARY KEY,
    title      TEXT    NOT NULL,
    pitch      TEXT    NOT NULL,           -- what the player does, in a sentence or two
    notes      TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
) STRICT;

-- The gameplay terms (keys of config/taxonomy.toml) that describe the idea. Comparable games
-- are found through these.
CREATE TABLE idea_tags (
    idea_id INTEGER NOT NULL REFERENCES ideas (idea_id),
    term    TEXT    NOT NULL,
    PRIMARY KEY (idea_id, term)
) STRICT, WITHOUT ROWID;

-- Games the owner names as "like what I want to make".
CREATE TABLE idea_refs (
    idea_id  INTEGER NOT NULL REFERENCES ideas (idea_id),
    game_id  INTEGER NOT NULL REFERENCES games (game_id),
    note     TEXT,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (idea_id, game_id)
) STRICT, WITHOUT ROWID;

-- A saved copy of the evidence for an idea at one moment, optionally with the owner's verdict.
-- A verdict is always stored together with the evidence it was given on, so it can be read
-- later against what was actually known. Rows are never changed. An idea's status is the
-- verdict of its newest report that has one.
CREATE TABLE idea_reports (
    report_id        INTEGER PRIMARY KEY,
    idea_id          INTEGER NOT NULL REFERENCES ideas (idea_id),
    created_at       INTEGER NOT NULL,     -- always the moment the row was written
    source           TEXT    NOT NULL,
    score_run_id     INTEGER,              -- the score run the evidence came from, if any
    method_version   TEXT,
    taxonomy_version TEXT    NOT NULL,
    verdict          TEXT CHECK (verdict IS NULL OR verdict IN ('pursue', 'park', 'drop')),
    reasoning        TEXT,                 -- required with a verdict
    pack             TEXT    NOT NULL,     -- JSON: the whole evidence pack as it stood
    CHECK (verdict IS NULL OR reasoning IS NOT NULL)
) STRICT;
CREATE INDEX ix_idea_reports_idea ON idea_reports (idea_id, created_at);
