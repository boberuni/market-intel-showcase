# ADR 0012: Idea validation gathers evidence; the verdict is the owner's and is stored with it

- **Status:** Accepted
- **Date:** 2026-12-07

## Context
Phase 4 is where the tool meets the question it exists for: "should I build this game?". That
is exactly the question the data cannot answer. Tags are mostly guesses from names, scores are
hypotheses, the general ranking score did no better than chance on synthetic data, and on the
live source there is not yet enough history to score anything. A tool that printed "this idea
scores 7/10" would be inventing confidence it does not have, and it would be the most
persuasive number on the screen.

There is a second risk: hindsight. A decision looked up months later is judged against what is
known *then*, unless what was known *at the time* was kept.

## Decision
1. **The tool gathers, it does not judge.** `gameplay/ideas.py` builds an *evidence pack* for an
   idea from numbers already stored: demand per tag, how many games share its tags, the closest
   games, the owner's own notes and predictions on them. It computes no idea score and writes no
   recommendation. Tests check that the note and the page contain no advice wording.
2. **What is unknown is said first.** Every pack has a `gaps` list in plain words (no score run,
   a tag with too few games, most tag matches being guesses, no play notes). The page and the
   note show it above the numbers.
3. **Every part carries its evidence level.** Tag membership and demand are *hypothesis*, sizes
   and growth are *derived*, the pitch, notes and verdict are *opinion*. Each shared tag on a
   comparable game shows whether it is a guess from a name, the provider's label, or confirmed
   by the owner.
4. **A verdict is stored with the evidence it was given on, and never edited.** `idea_reports`
   holds the whole pack as JSON, the verdict (pursue, park, drop) and the owner's reasoning,
   stamped with the real clock. A verdict needs a reason. A new verdict is a new row; the idea's
   status is the newest one. Editing the idea later does not change what a saved report says.
5. **No AI in this phase.** The plan foresaw AI-drafted judgment sections. They are left out:
   exporting live data to an AI assistant needs a permission no provider has given, and a
   drafted judgment is the thing most likely to be mistaken for a finding.
6. **Notes go to `exports/`, not into the vault.** `mi idea export` writes a Markdown note with
   front matter into a gitignored folder. Copying it into a research vault is the owner's step.

## Alternatives considered
- **An opportunity score per idea.** Rejected for now: it would combine unvalidated inputs into
  one number. The plan keeps opportunity indexes for Phase 5, after real history exists.
- **Storing only the verdict, and re-deriving the evidence later.** Rejected: derived tables are
  pruned and tags change, so "the evidence at the time" could not be rebuilt honestly.
- **Editable verdicts.** Rejected for the same reason predictions cannot be backdated.

## Costs
- A saved report is a full copy of the pack (a few kilobytes each).
- The pack is only as good as the tags. On real names the first run showed every tag match on
  the closest games to be a guess; the pack says so, but it cannot fix it. Confirming tags by
  playing the games is still manual work.
- Without an idea score there is nothing to sort ideas by except the owner's own status.

## What would change this decision
Months of real history, plus a validated tag set, would make a per-idea opportunity figure
worth testing (Phase 5). It would still be labelled a hypothesis and kept apart from the verdict.
