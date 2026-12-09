-- 0005_count_trust: player counts that may not be real players.
--
-- A provider's player count says how many clients are connected, not how many people are
-- playing. Some games run automated accounts ("bots"), and in others real players leave an
-- idle character running. The method flags counts that look unusual (docs/methodology.md
-- section 16); this migration adds the two things the flag needs in storage.

-- The owner's own word on one game's player count. It wins over the method's flag:
--   distrust: leave this game out of the trusted totals, flagged or not;
--   trust:    keep it in, even if the method flags it.
-- An owner record like tag_decisions: nothing automatic ever writes or removes a row here.
CREATE TABLE count_marks (
    game_id   INTEGER PRIMARY KEY REFERENCES games (game_id),
    mark      TEXT    NOT NULL CHECK (mark IN ('distrust', 'trust')),
    note      TEXT    NOT NULL DEFAULT '',
    marked_at INTEGER NOT NULL
) STRICT;

-- Tag demand both ways: the totals that were already stored count every tagged game; these
-- count the tag again without the games that were set aside (flagged and not trusted by the
-- owner, or distrusted by the owner). Rows written before this migration keep 0 and NULL:
-- NULL means "not computed", never zero players.
ALTER TABLE tag_demand ADD COLUMN set_aside_games INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tag_demand ADD COLUMN players_trusted REAL;
ALTER TABLE tag_demand ADD COLUMN growth_trusted REAL;
