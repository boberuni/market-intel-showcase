# Market Intel

[![CI](https://github.com/boberuni/market-intel-showcase/actions/workflows/ci.yml/badge.svg)](https://github.com/boberuni/market-intel-showcase/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![TypeScript](https://img.shields.io/badge/TypeScript-React%2019-blue)

A market-research tool for deciding **what Roblox game to build next**. It collects player-count
history for hundreds of games on a schedule, stores every observation in a versioned SQLite
database, scores which games and gameplay types are growing, and shows the results in a local
React dashboard where every number says how far it can be trusted. Its aim is to spot small
games that are starting to grow and kinds of game that players want more of, early enough to act on.

This repository is a **showcase version**: a curated public mirror of a private repository
(78 commits there since 2026-12-03), not its full history. It runs entirely on a built-in
synthetic market of 600 fictional games ("Lava Llama Tycoon" and friends) and a fake data
provider, so you can run the whole pipeline with no network access and no API key. The full
project is private; I am happy to walk through the code on request. It also holds the
[MCP server and agent eval](#mcp-server-and-agent-eval) from the private tool, with their
measured results.

![Overview page of the dashboard, on synthetic demo data](docs/screenshots/overview.png)

## At a glance

| | |
|---|---|
| **Backend** | Python 3.13, SQLite (WAL, STRICT tables), FastAPI, pydantic, httpx |
| **Frontend** | React 19, TypeScript, Vite, Tailwind, Apache ECharts; designed in Figma first |
| **Quality** | 337 Python tests (94 % coverage), 58 dashboard tests, ruff, mypy `--strict`, oxlint, gitleaks |
| **CI** | GitHub Actions: lint, formatting, types, tests with a coverage floor, dashboard build, secret scan |
| **Size** | about 12,000 lines of Python and 5,500 of TypeScript, plus about 3,000 lines of design docs |

## Screenshots

All screenshots show the synthetic demo data; every game in them is fictional.

| Category list with explanations | A game's page |
|---|---|
| ![Rapid breakouts category](docs/screenshots/category.png) | ![A game's page](docs/screenshots/game.png) |

| Demand per gameplay tag |
|---|
| ![Tag demand page](docs/screenshots/tags.png) |

## MCP server and agent eval

- **The MCP server** (`src/marketintel/mcp/`, official Python SDK) gives an AI application four
  read-only tools: `search_games`, `game_history`, `top_games` and `compare_games`. Every call
  opens the database read-only (`mode=ro`, `PRAGMA query_only`), retries a locked file a few
  times, validates every argument, never returns a creator name, and reads only the tool's own
  samples, never a vendor's.
- **The agent eval** (`evals/`, outside the product package) asks Claude 53 questions with known
  answers, through those tools only, about one frozen copy of the database. Each expected
  answer comes from its own SQL, written apart from the server's queries, so a server bug
  cannot write its own answer key. It runs once with one-line tool descriptions (v1) and once
  with descriptions that spell out the definitions (v2); nothing else changes. Reports give
  accuracy, tool calls, time, tokens and cost, and label every failure. See
  [evals/README.md](evals/README.md).
- **The data** behind the results: player-count samples of public Roblox games collected by the
  private tool (data as of 2026-12-16 23:23 UTC). That database is not published. The questions
  name games by Roblox universe id, and the public reports name questions by id only.
- **Running it here:** the server reads the private tool's per-sample table, which the
  synthetic demo database does not have, so there is nothing in this repository to point it
  at. The tests build a small fictional database and run the server, the harness and the
  grader against it with a scripted fake model (`py -m uv run pytest`, no key, no network).

**Results.** Two models × two description sets, 53 questions × 3 repeats each, one snapshot
(Claude Haiku 5.5 at effort medium; Claude Haiku 4.5 with no effort setting and thinking left
off). Compare v1 with v2 within one model only: the models also differ in thinking and price.

| Model | Descriptions | Core set (34 × 3) | Hard set (19 × 3) | Both (53 × 3) | Top failures |
|---|---|---|---|---|---|
| Haiku 5.5 | v1 | 101 / 102 (99.0%) | 50 / 57 (87.7%) | 151 / 159 (95.0%) | `should_be_unknown` 3, `answered_unknown` 3, `wrong_game` 2 |
| Haiku 5.5 | v2 | 102 / 102 (100%) | 54 / 57 (94.7%) | 156 / 159 (98.1%) | `should_be_unknown` 2, `tool_error` 1 |
| Haiku 4.5 | v1 | 99 / 102 (97.1%) | 50 / 57 (87.7%) | 149 / 159 (93.7%) | `wrong_value` 6, `wrong_game` 3, `should_be_unknown` 1 |
| Haiku 4.5 | v2 | 102 / 102 (100%) | 55 / 57 (96.5%) | 157 / 159 (98.7%) | `should_be_unknown` 1, `answered_unknown` 1 |

| Model | Descriptions | Tool calls / question | Seconds / question | Output tokens | Input tokens | Cost |
|---|---|---|---|---|---|---|
| Haiku 5.5 | v1 | 2.17 | 3.09 | 65,063 | 932,892 | $0.1258 |
| Haiku 5.5 | v2 | 2.03 | 2.46 | 45,201 | 1,035,308 | $0.1261 |
| Haiku 4.5 | v1 | 2.35 | 3.42 | 48,588 | 923,099 | $1.1660 |
| Haiku 4.5 | v2 | 2.23 | 3.12 | 42,936 | 1,018,599 | $1.2333 |

- **v2 was more accurate on both models, by small margins:** 5 answers in 159 on Haiku 5.5
  and 8 on Haiku 4.5. The gaps come from a handful of questions (3 on 5.5, 4 on 4.5, besides
  `hx-04` below), mostly ones v2's descriptions spell out: which tool reports visits gained in
  a window, what each ranking metric and `days` window mean. Three repeats of 53 questions on
  one snapshot cannot say how far this generalises.
- **The core set alone was too easy** to tell the versions apart on Haiku 5.5 (101 vs 102 of
  102); that is why the hard set was written, and it was committed before it was run. The
  descriptions were not changed after any run.
- **The trade-off is input tokens.** v2's longer descriptions go out with every request:
  about 11% more input tokens on Haiku 5.5 and 10% more on Haiku 4.5, against 31% and 12%
  fewer output tokens and answers 21% and 9% faster. On Haiku 5.5 the cost came out about the
  same ($0.1258 vs $0.1261); on Haiku 4.5, which bills input at 10 times the rate, v2 cost
  about 6% more.
- **One question is faulty for every run:** `hx-04` expects "unknown", but its wording ("counted
  back from the newest sample") can fairly be read as the game's own newest sample. It was left
  as committed.
- Every run and what failed, read from the private transcripts (not published, they name real
  games), is in [evals/reports/](evals/reports/): the
  [core runs](evals/reports/2026-12-17-build-b/README.md), the
  [hard set](evals/reports/2026-12-17-hard/README.md) and
  [Haiku 4.5](evals/reports/2026-12-17-haiku-4-5/README.md). Total API spend: about $2.80.

## Architecture

```mermaid
flowchart LR
    S[Data provider<br/>or synthetic vendor] -->|paced HTTP,<br/>daily budget| C[Collector<br/>scheduled jobs]
    C -->|one transaction<br/>per response| D[(Versioned SQLite<br/>every value kept with<br/>when it was learned)]
    D --> A[Trend scoring<br/>matched windows,<br/>versioned method]
    A -->|scores, categories,<br/>explanations| D
    D --> F[FastAPI<br/>read-only REST,<br/>OpenAPI contract]
    F --> W[React dashboard<br/>types generated<br/>from the contract]
```

- **Sources** (`src/marketintel/sources/`): every provider sits behind one `DataSource` protocol.
  The collector never sees a provider's JSON, which is what lets the synthetic vendor stand in
  for a real one.
- **Collector** (`collect/`): Windows Task Scheduler starts a short run every 15 minutes. It
  takes a lease, runs whatever jobs are due, and catches up by itself after the PC was off.
- **Storage** (`db/`): plain SQL migrations with checksums, typed repository functions, no ORM.
  Demo and live databases are separate files that refuse each other's data.
- **Analysis** (`analysis/`): growth, trend and spike measures, seven category lists, a
  validation harness, and a check for player counts that look inflated.
- **Gameplay layer** (`gameplay/`): a reviewable vocabulary of 74 gameplay tags, demand per
  tag, play notes, a prediction journal, and idea validation that gathers evidence but never
  rates an idea.
- **API and dashboard** (`api/`, `web/`): a FastAPI service bound to localhost, and a React app
  whose TypeScript types are generated from the API's OpenAPI schema, so a contract change
  breaks the build instead of the page.

The full walkthrough, module by module, is in [docs/architecture.md](docs/architecture.md), and
the key decisions are recorded as ADRs in [docs/adr/](docs/adr/).

## Run the demo

Needs Windows (the scheduler script and paths assume it), Python 3.13 with
[uv](https://docs.astral.sh/uv/), and Node.js LTS for the dashboard.

```powershell
py -m pip install --user uv              # 1. the tool that manages the Python environment
py -m uv sync --locked                   # 2. install the exact locked dependencies
py -m uv run mi demo seed                # 3. simulate two weeks of collection (about a minute)
py -m uv run mi analyze                  # 4. score the games and print each category's top
py -m uv run mi validate                 # 5. check the method against the planted answers
cd web; npm ci; npm run build; cd ..     # 6. build the dashboard
py -m uv run mi serve                    # 7. open http://localhost:8000
```

Databases go to `%LOCALAPPDATA%\MarketIntel` (set `MI_DATA_DIR` to change it). `mi --help`
lists the other commands: `health`, `backup create|verify|restore`, `game`, `tag`, `tags`,
`journal`, `idea`, `count` and more.

## Testing and CI

```powershell
py -m uv run pytest                  # unit and integration tests: no network, simulated clock
py -m uv run pytest -m perf -s       # performance benchmarks (run separately)
py -m uv run ruff check .; py -m uv run ruff format --check .; py -m uv run mypy
cd web; npm test; npm run lint; npm run typecheck
```

- **No test touches the network.** HTTP goes through an injected transport, so tests plug in
  the fake vendor and drive a simulated clock: a "week of collection" runs in seconds.
- **Failure paths are tested, not just the happy path:** 429 with `Retry-After`, 5xx,
  timeouts, malformed JSON, a crash halfway through a run, two runs starting at once, a 5-day
  outage that has to be back-filled, and a migration that fails halfway.
- **Performance is measured, not assumed.** 2.1 million rows load in about 17 s; one game's
  90-day series reads in under 10 ms; a full scoring run over 600 games takes under a second.
  The figures, with the machine they were measured on, are in
  [docs/performance.md](docs/performance.md).
- **CI** ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs three jobs on every push:
  Python lint, formatting, strict types and tests with an 85 % coverage floor (on Windows,
  where the tool runs); the dashboard's lint, types, tests and production build; and a
  gitleaks scan for committed secrets.

## Design decisions and what I learned

**Versioned storage, to avoid look-ahead bias.** Providers revise old values. If the database
simply overwrote them, any backtest would quietly use information that did not exist on the
day being tested, and the method would look better than it is. So a value is never updated in
place: a changed value becomes a new version stamped with when it was learned, and every query
can ask "what did we know at time T?". A scoring run for a past date uses exactly that view.
The cost is a little storage and more careful queries ([ADR 0003](docs/adr/0003-evidence-levels-and-versioned-observations.md)).

**A request budget that survives crashes.** Free data APIs allow a fixed number of requests a
day. Counting them in memory breaks the moment the program crashes or two copies start
together. Instead, every request first reserves a slot in a SQLite ledger inside a transaction,
and settles it afterwards. A reservation left behind by a crash counts as spent (the safe
assumption), lower-value jobs stop first as the budget runs down, and a lease stops two runs
from overlapping ([ADR 0007](docs/adr/0007-request-budget-ledger-and-run-lease.md)).

**Validating against planted patterns.** With no labelled real data, there was nothing to
check the scores against. So the demo is a deterministic synthetic market where each game is
generated from a known pattern (breakout, steady growth, spike, update bump, decline,
resurgence and more) plus noise, daily and weekly rhythms and gaps. `mi validate` scores the
noisy data and checks the results against the known answers and against simple baselines.
That found real bugs (a "resurgence" rule that was listing ordinary breakouts) and some honest
weaknesses: five of the seven categories hold up well under noise, but the early-signal rule
misses most planted cases, and the general ranking score's top 20 was no better than chance.
Those results are written up rather than tuned away ([docs/methodology.md](docs/methodology.md),
section 11.5).

**Other choices worth a look:**
- Missing data stays missing. An hour with no reading is a gap, never a zero, and growth is
  only compared on hours present in both windows.
- Every number on screen carries an evidence level (observed, derived, inferred or hypothesis),
  so a guess is never shown as a fact.
- Damped growth, `ln((R + k) / (B + k))`, so a game going from 5 to 50 players does not
  outrank one going from 1,000 to 2,000.
- No AI runs inside the tool. AI help goes through exported files, and nothing an AI suggests
  takes effect until a person accepts it.

## Documentation

| Document | What it covers |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How the code is organised, with diagrams and a walkthrough of every module |
| [docs/adr/](docs/adr/) | Architecture decision records: the key choices and their trade-offs |
| [docs/methodology.md](docs/methodology.md) | How trends are measured, what the synthetic checks showed, and what the data cannot say |
| [docs/design.md](docs/design.md) | The dashboard design, made in Figma first |
| [docs/performance.md](docs/performance.md) | Measured performance and the machine it was measured on |
| [web/README.md](web/README.md) | How the dashboard is built, run and tested |

## Licence

Copyright © 2026. All rights reserved. The code is shown here for review; no licence to use,
copy or redistribute it is granted.
