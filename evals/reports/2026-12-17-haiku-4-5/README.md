# The same eval on Claude Haiku 4.5, 2026-12-17

The second model in a 2 × 2 (model × descriptions). Same snapshot (`snapshot.db`, sha256
`c6cd38b9…dafc17`, data as of 2026-12-16 23:23:48 UTC), same 53 questions (the core 34 and the
hard 19, `--questions all`), 3 repeats, turn cap 8, max tokens 8000. Haiku 4.5 refuses the
`effort` setting, so it was sent none, and no thinking setting, so it ran with thinking off
(Haiku 5.5 ran at effort medium, thinking by default). The descriptions and questions are the
committed ones; nothing was changed after these runs. A 2-question smoke run (v1, 2 / 2,
$0.0070) came first; it is not kept here. Private details are not in git: they name real games.

| Run | Questions | Correct | Tool errors | Cost |
|---|---|---|---|---|
| `20261217T024440Z-v1` | 53 × 3 | 149 / 159 (93.7%) | 0 | $1.1660 |
| `20261217T025356Z-v2` | 53 × 3 | 157 / 159 (98.7%) | 0 | $1.2333 |

[The comparison](compare-20261217T024440Z-v1-vs-20261217T025356Z-v2.md) (one model, v1 vs v2)
was written by `python -m evals.compare`. Compare runs within one model; the main README's grid
puts both models side by side.

## What the failures were (read from the private details)

v1 lost 10 answers on 5 questions, v2 lost 2 on 2:

- **`ranking-05` (top 3 of a genre by peak in the last 7 days): v1 0 / 3, v2 3 / 3.** Every v1
  attempt ranked by `metric=current` with `days=7`, so it got the current top 3, not the peak
  top 3. v2's `top_games` description defines each metric and says `days` applies to
  peak/average.
- **`hx-16` (visits gained by two games over 7 days, as a difference): v1 0 / 3, v2 2 / 3.**
  v1 subtracted the two games' lifetime visit totals from `game_history`. The one v2 failure
  answered "unknown" for the same reason v1 failed on Haiku 5.5: it did not use
  `compare_games`, the only tool that reports visits gained in a window.
- **`hx-17` (spread of daily averages over 7 full UTC days): v1 1 / 3, v2 3 / 3.** Two v1
  attempts asked for `days=7` of daily rows, which ends on the newest (partial) day and so
  missed the first day asked about. v2 says `days` counts back from the newest sample.
- **`hx-05` (a name that is part of another game's name): v1 2 / 3, v2 3 / 3.** One v1 attempt
  searched with `limit=1`, got the look-alike game first and answered its peak (labelled
  `wrong_value`: the answer is a number, so the grader checks the value).
- **`hx-04`: v1 2 / 3, v2 2 / 3.** The question whose wording is ambiguous ("counted back from
  the newest sample" can be read as the game's own newest sample); it stays as committed. Here
  one answer in each version took that reading.

Haiku 4.5 got `hx-12` (visits gained, three games) right 6 / 6 with both description sets
(Haiku 5.5 with v1 got it 0 / 3, but that is a different model with thinking on, so not a
like-for-like comparison).
