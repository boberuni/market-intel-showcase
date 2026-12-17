# The hard set, run on 2026-12-17

The 19 questions in `evals/questions_hard.toml` (`hx-01` to `hx-19`) were committed and pushed
(590e84b) before any of these runs, and neither the questions nor the tool descriptions were
changed after them. All runs: Claude Haiku 5.5, effort medium, turn cap 8, max tokens 8000, on
`snapshot.db` (sha256 `c6cd38b9…dafc17`, data as of 2026-12-16 23:23:48 UTC, the same snapshot
as the core runs). A 2-question smoke run (v1, 2 / 2, $0.0015) came first; it was not kept here.
The private details (question texts, expected values, answers) are not in git: they name real
games. The questions file does hold Roblox universe ids, which are public, so the games can be
looked up from it.

| Run | Questions | Correct | Tool errors | Cost |
|---|---|---|---|---|
| `20261217T020741Z-v1` | 19 × 3 | 50 / 57 (87.7%) | 0 | $0.0541 |
| `20261217T021113Z-v2` | 19 × 3 | 54 / 57 (94.7%) | 6 | $0.0520 |

[The comparison](compare-20261217T020741Z-v1-vs-20261217T021113Z-v2.md) was written by
`python -m evals.compare`.

## What the failures were (read from the private details)

- **`hx-12` and `hx-16`, visit gains over a window: v1 2 / 6, v2 6 / 6.** The only tool that
  reports visits gained in a window is `compare_games`. In the 4 failed v1 attempts the model never
  called it: it read `game_history`, saw only lifetime visit totals, and
  either answered "unknown" (3 times) or ranked games by average players instead (once,
  `wrong_game`). With v2, whose `compare_games` description says it reports "visits gained in the window", it called
  `compare_games` and was right every time. This is the one place the two description sets
  measurably changed accuracy.
- **`hx-04`, a game with no sample in the last 3 days: 0 / 3 for both.** The right answer is
  "unknown", but all 6 answers averaged the game's own last 3 days of data instead (one v2
  attempt also hit a tool error on the way, so its label is `tool_error`). The question
  says "counted back from the newest sample", and the model read that as the game's own newest
  sample, not the newest in the database. That reading is fair, so this is a fault in the
  question's wording, not in the model or the tools. It is left as committed (changing it after
  seeing results would not be fair) and it costs both versions the same 3 answers. Without it
  the hard set is v1 50 / 54 and v2 54 / 54.
- v2 had 6 tool errors in total (e.g. `compare_games` called with one game id, which the tool
  refuses); the model recovered from all but one, which is counted in the `hx-04` failures
  above (labelled `tool_error`).

Snapshot paths in these files are shortened to `snapshot.db`.
