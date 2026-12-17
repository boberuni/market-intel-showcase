# Agent evaluation: does a model answer market questions correctly through the MCP server?

This folder measures how well a model (Claude Haiku 5.5, and Claude Haiku 4.5 with `--model`)
answers 53 questions (a core set of 34 and a hard set of 19) about the collected Roblox data
when its only way to the data is the read-only MCP server in
`src/marketintel/mcp/`. It runs the same questions twice, once with the plain **v1** tool
descriptions and once with the more explicit **v2**, and compares the two. The tools, the
questions, the system prompt and the model settings are identical in both runs; only the tool
descriptions differ.

It lives outside `src/marketintel` on purpose: the product never calls an AI service
(a project rule), and a test fails if anything in `src/marketintel` imports `anthropic`.

> **Results** are in `reports/` (public reports only: questions by id, no game names) and are
> summarised in the main README. The v2 descriptions were written before any real run, and the
> hard set was committed before it was run.
>
> **In this showcase:** the MCP server reads the private tool's per-sample table
> (`player_samples`: one row per game per poll). The showcase's synthetic demo database stores
> hourly buckets instead and has no such table, so there is no database here to point the
> server or the eval at, and no real database is published. The tests build a small fictional
> database with that table (`tests/mcp_fixture.py`) and run the server, the harness and the
> grader against it, with a scripted fake model.

## What you need

- `ANTHROPIC_API_KEY=...` in `.env` in the project folder (gitignored). It is read only by
  `evals/secrets.py` with `dotenv_values`, which does **not** put it into the environment. It is
  never printed, logged or written to a report, and the MCP server's process never sees it.
- The `eval` dependency group (`anthropic`, `pandas`), installed by `py -m uv sync`.
- A frozen snapshot of the database (next section).

Cost: Haiku 5.5 is $0.10 per million input tokens and $0.50 per million output tokens (prompts
up to 100K tokens). Every run stops by itself once its cost passes `--budget-usd` (default
$1.00); pass a smaller value to keep several runs inside $1 together.

## 1. Freeze a snapshot

```powershell
py -m uv run python -m evals.snapshot
```

This copies `market.db` with SQLite's backup API (the collector keeps running), switches the
copy to a single-file journal, records when it was taken and its newest sample in the copy's
`db_meta`, and prints the path and sha256. The copy goes into the data folder, never into git.
Use the same snapshot for v1 and v2, or the comparison is not fair (the compare report warns).

"Now" in every question is the snapshot's newest sample, not today's date, so a snapshot gives
the same answer key every time.

## 2. Smoke run (two questions)

```powershell
py -m uv run python -m evals.run --db C:\path\to\eval-snapshot-....db --descriptions v1 --limit 2 --budget-usd 0.05
```

Check that it prints one line per question and writes the report files.

## 3. The two real runs

```powershell
py -m uv run python -m evals.run --db <snapshot.db> --descriptions v1
py -m uv run python -m evals.run --db <snapshot.db> --descriptions v2
```

`--questions core|hard|all` picks the question set. **`core`** (the default) is
`questions.toml`: the 25 first questions plus a hard tier, `hard-01` to `hard-09`, added after
both description versions scored 25/25 on an earlier set (a ceiling that cannot show a
difference). The hard tier asks for the current count of two games last sampled hours ago
(the right answer is `ANSWER: unknown`: such questions carry `allow_unknown = true`, and a
number there is the failure `should_be_unknown`), games whose name is part of another game's
name, a 3-day ranking of three games, the lowest daily average over full days, a genre with its
sub-genres and a peak within one UTC day. This is the set the published results come from.
**`hard`** (`questions_hard.toml`, 19 questions, `hx-01` to `hx-19`) was written, checked and
pushed before any paid run on it, and the descriptions were not changed afterwards. It mixes
four questions whose right answer is "unknown" (a stale game, a game that never recorded visits,
a day before tracking began, a window with no samples), look-alike names (another game's name
contains the asked one), questions that need several steps (the date of a peak, then that day's
average), two tools combined (a genre ranking, then that game's all-time peak), and ranges and
aggregates with tolerances (the spread of daily averages, a visit-gain difference). Before it was
committed, every expected value was checked on the snapshot: no tie decides a game or a rank,
and the value agrees with what the MCP tools return. The six questions once kept in
`questions_extra.toml` (never run) are folded in. `all` is both sets.

`--repeats N` asks every question N times (a model does not answer the same way every time, so
repeats show how stable an accuracy is; they cost N times as much). Other options:
`--turn-cap` (default 8 requests per question), `--max-tokens` (default 8000 per response),
`--reports-dir`.

`--model` picks the model: `claude-haiku-5-5` (the default; effort `medium`, which thinks by
default) or `claude-haiku-4-5` (it refuses an effort setting, so it is sent none, and no
thinking setting either, so it runs with thinking off). Each report records the model, and the
comparison warns when two runs used different models: compare v1 and v2 within one model.

Exit code 0 when the run finished, 1 when the budget stopped it, 2 for a bad argument.

## 4. Compare

```powershell
py -m uv run python -m evals.compare evals\reports\<v1 run>.json evals\reports\<v2 run>.json
```

writes `evals/reports/compare-<v1 run>-vs-<v2 run>.md`: accuracy, tool calls, errors, seconds,
tokens and cost side by side, accuracy per kind of question, the top failure labels and which
questions got better or worse. It warns when the two runs used a different snapshot, model,
effort or question set.

## What the reports contain

| File | Contents | In git? |
|---|---|---|
| `reports/<stamp>-<v>.md` and `.json` | Snapshot path, sha256 (and whether it was unchanged after the run), taken-at and data-as-of times, model, effort, descriptions version, totals, accuracy per kind, the top-3 failure labels, one row per question **by id only** | Yes, safe to commit |
| `reports/private/<stamp>-<v>-details.json` | Question text with game names, expected and actual values, the model's final text, every tool call with its arguments and errors | No (`private/` is gitignored) |

Failure labels, one per failed attempt:

| Label | Meaning |
|---|---|
| `wrong_value`, `wrong_game`, `wrong_date` | A well-formed answer that is wrong |
| `tool_error` | A wrong answer, and at least one tool call in that attempt returned an error |
| `no_answer_line` | No `ANSWER:` line at all |
| `unparseable_answer` | An `ANSWER:` line that does not follow the format (for example `1,234`) |
| `answered_unknown` | `ANSWER: unknown` (every question here can be answered) |
| `turn_cap` | Still calling tools after the turn cap |
| `refusal`, `max_tokens`, `model_context_window_exceeded` | The response stopped for that reason |
| `budget_stop`, `no_expected` | Not scored: the budget stopped the run, or the snapshot cannot answer the question |

## How it works

| File | Job |
|---|---|
| `questions.toml` | The 34 questions: five each of current players, peak players, comparisons, history so far and rankings, then the hard tier `hard-01` to `hard-09`. No trend predictions. Each names its games by universe id and carries its own SQL for the expected answer, an answer type and a tolerance |
| `questions_hard.toml` | The hard set, 19 questions in the same format (`--questions hard`) |
| `questions.py` | Loads them, fills in each game's newest name from the snapshot, runs the answer-key SQL. That SQL is written independently of the server's queries, so a server bug cannot write its own answer key |
| `harness.py` | The manual tool loop (below), the system prompt, the budget |
| `model.py` | The model behind a small `Protocol` (tests use a fake), the models `--model` can pick, and the price maths per model |
| `grading.py` | Finds the last `ANSWER:` line and grades it: numbers within tolerance, a game by its game_id, universe_id or place_id, lists in order, dates exactly |
| `report.py` | pandas scoring and the report files; the comparison |
| `run.py`, `compare.py` | The command lines |
| `snapshot.py`, `secrets.py` | Freezing the database; the key and the data folder |

The loop, per question: send the question with the tool list; check `stop_reason` first
(`refusal`, `max_tokens`); append the response content unchanged as the assistant turn
(Haiku 5.5 thinks by default and its thinking blocks must go back exactly as received); run
every `tool_use` block through the MCP client and return all `tool_result` blocks in one user
message, with `is_error` set for failed calls; stop at `end_turn` and grade. No temperature, no
thinking budget, no forced tool choice, no prefill; `output_config={"effort": "medium"}` is sent
explicitly so runs stay comparable.

The server is started as `python -m marketintel.mcp --db <snapshot> --descriptions <v>` over
stdio. It opens the file read-only (`mode=ro` plus `PRAGMA query_only`), so the snapshot cannot
change; the report records whether its sha256 was the same after the run.

## Tests

`tests/unit/test_eval_grading.py` and `tests/integration/test_eval_harness.py` run all of this
with scripted `anthropic.types.Message` objects, the in-process MCP server and a tiny made-up
database (`tests/mcp_fixture.py`): no key, no network, never the snapshot.

## The first real run

[`reports/first-run-2026-12-17-build-a/`](reports/first-run-2026-12-17-build-a/) holds the
first run, kept as measured. It came from an earlier build's code and its own 25 questions, not
from this harness or `questions.toml`, so `compare` cannot read it. Its expected values and
answers were removed because they name real games.

## Known limits

- 34 questions is a small set: one question is about 3 percentage points. Use `--repeats` before
  reading much into a small difference between v1 and v2.
- The answer key and the server were written by the same project. The SQL is separate and a
  test checks that the two agree on the fixture for a sample of the questions, but a shared misunderstanding of a definition would
  not show up.
- Questions about "current" players depend on the hot games having a fresh sample at the
  snapshot's newest moment. A question the snapshot cannot answer is reported as `no_expected`
  and not asked.
