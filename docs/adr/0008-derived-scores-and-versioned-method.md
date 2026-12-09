# ADR 0008: Scores are derived data, stamped with a versioned method

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
Phase 2 turns stored player counts into growth figures, labels ("rapid breakout") and
rankings. Every threshold behind them is a judgment call that will change once real data
exists. Two things must stay possible: tracing any old result back to the rules that made it,
and recomputing a result for a past date without using anything learned later.

## Decision
1. **Scores are derived, never a source of truth.** They live in their own tables
   (`score_runs`, `game_scores`, `category_members`, `category_stats`, `market_index`) and are
   rebuilt from the Phase 1 tables. Nothing in Phase 1's tables is changed by scoring.
2. **Every run records its method.** `score_runs` stores `method_version` and the full set of
   thresholds as JSON. Changing a threshold means changing the version (`[method]` in
   `config/settings.toml`).
3. **One code path for "now" and "then".** `run_analysis(as_known=True)` reads only rows
   ingested by the given time, through the versioned series of ADR 0003. A test deletes
   everything after a past date and checks that the scores for that date do not change.
4. **Pure functions in the middle.** `stats`, `windows`, `features` and `categories` take plain
   values and return plain values. The engine does the loading and storing around them.
5. **Unknown is `NULL`.** A game with too little data has no growth figure and is absent from
   the lists. It is never given a zero or placed last.
6. **Per-game rows are pruned** to the latest 30 runs; list membership is kept for every run.

## Alternatives considered
- **Compute scores in SQL views.** No stored state, but the matched-slot and Theil-Sen logic is
  awkward in SQL, hard to unit test, and views cannot record which thresholds applied.
- **Store only the latest scores.** Simpler, but "was this game on the list three weeks ago?"
  and "which rules produced that?" become unanswerable.
- **Keep every per-game row forever.** About 0.8 MB per run at 550 games; several hundred MB a
  year for data that can be recomputed.
- **numpy / pandas for the maths.** Faster for large arrays, but a run over about 550 games
  takes under a second in plain Python (see `docs/performance.md`), and plain code is easier to
  read and check by hand.

## Consequences
- A result is always explainable: the run, its method version, its thresholds, and the
  sentences stored with each listed game.
- Backtests need no special data path.
- Recomputing old per-game rows after pruning costs a run each.

## What would change this
A tracked set large enough that a run takes minutes (then: incremental rollups or numpy), or a
need to compare many method versions side by side (then: a table of runs per version).
