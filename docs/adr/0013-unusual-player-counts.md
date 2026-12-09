# ADR 0013: Flag unusual player counts, store totals both ways, and let the owner overrule

- **Status:** Accepted
- **Date:** 2026-12-08

## Context
The owner pointed out that some games run bots: a count of 500,000 "players" that is not people.
The tool took every count at face value, so one such game would inflate its tag's demand, the
evidence shown for an idea, and its own place in the lists. The stored data cannot prove
botting: a game where real players leave an idle character running looks the same.

## Decision
1. **Flag, do not judge.** `analysis/unusual.py` looks for three signs (a count that barely
   moves over a day, sessions of implausible length, far fewer favourites per visit than the
   typical game) and labels a game `unusual_count` on either of the first two. The label is a
   hypothesis and its wording never says "botted".
2. **Nothing is removed.** A flagged game stays in every list with its label. Tag demand is
   stored twice: with every game, and without the games that were set aside.
3. **The owner's word wins, both ways.** `count_marks` holds one mark per game: `distrust` sets
   a game aside whether or not it is flagged, `trust` keeps a flagged game in. It is an owner
   record like a tag verdict: nothing automatic writes one.
4. **Which games are flagged is for the owner to look at** (`mi count list`). The thresholds
   are starting values chosen by judgment (methodology 16.4).

## Alternatives considered
- **Drop flagged games from the totals.** Rejected: the rule is unvalidated, and a silent
  removal hides the very games worth a second look.
- **A "bot probability" score.** Rejected: there is no labelled data to fit one to, and a
  percentage would claim a precision the signs do not have.
- **Only the owner's mark, no automatic signs.** Simpler, but it only covers games the owner
  already knows about.
- **Correct the market index too.** Left out: the index is computed before the per-game
  features, so it would need the flags of an earlier run. Recorded as a limitation.

## Consequences
- Migration `0005` adds `count_marks` and three columns to `tag_demand`.
- Until three full days of hourly data exist, only the session sign and the owner's mark work.
- A legitimate idle game will be flagged until the owner marks it `trust`.
- The rule can be wrong in both directions (methodology 16.3) and has not been checked against
  any real game.

## Later addition
A *few votes* sign (likes plus dislikes per visit far below the typical game) was added as
supporting evidence. Few favourites and few votes together raise the label; either alone does
not. Reading server lists or avatars was considered and refused: that is data about individual
accounts, which this tool stores none of.
