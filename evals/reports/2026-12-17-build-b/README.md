# Real runs on build B, 2026-12-17

All runs: Claude Haiku 5.5, effort medium, turn cap 8, max tokens 8000, on `snapshot.db`
(sha256 `c6cd38b9…dafc17`, taken 2026-12-16 23:33 UTC, data as of 2026-12-16 23:23:48 UTC;
unchanged after every run). They were made from a scratch copy of build B with the hard tier
(`hard-01` to `hard-09`) and `allow_unknown` added, which is the code and question set now in
this repository (`--questions core`, the default). The private details (question texts,
expected values, answers) are not in git: they name real games.

| Run | Questions | What it was | Correct |
|---|---|---|---|
| `20261217T001021Z-v1` | 2 | Smoke run (`--limit 2`) | 2 / 2 |
| `20261217T001036Z-v1`, `001145Z-v2` | 25 | The first 25, once each | 25 / 25 and 25 / 25 |
| `20261217T001604Z-v1`, `001748Z-v2` | 34 | First try with the hard tier, before `allow_unknown` questions were asked: the 2 "unknown" questions were skipped, so 32 were scored | 31 / 32 and 32 / 32 |
| `20261217T001930Z-v1`, `002115Z-v2` | 34 | All 34, once each | 34 / 34 and 34 / 34 |
| `20261217T002259Z-v1`, `002259Z-v2` | 34 × 3 | All 34, three times each (`--repeats 3`) | 101 / 102 and 102 / 102 |

The comparisons (`compare-*.md`) were written by `python -m evals.compare`. The headline is the
3-repeat one: the only failure in 204 attempts was one v1 answer to `ranking-05` (`wrong_game`).
That is 1 question in 102, too small a gap to call v2 more accurate.

Snapshot paths in these files were shortened to `snapshot.db`: the original full path held the
Windows user name.
