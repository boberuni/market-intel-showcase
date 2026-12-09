# Performance

Measured, not estimated. Reproduce with:

```powershell
py -m uv run pytest -m perf -s
```

The benchmark is [tests/perf/test_scale.py](../tests/perf/test_scale.py). It is excluded from the normal test run
because it takes about half a minute.

## What is measured

The planned scale for the first year: **1,000 games × 90 days of hourly data**. With about 2% of
buckets missing (as with a real provider) that is 2,119,246 rows.

| Check | What it stands for |
|---|---|
| Bulk load | Writing every row through the real write path (`repo.upsert_series`, one transaction per game), the same code the collector uses. Not a raw bulk insert. |
| One game's 90-day series | What a "game page" will read. |
| The same series "as known at" a past time | What a backtest reads (see [ADR 0003](adr/0003-evidence-levels-and-versioned-observations.md)). |
| Daily aggregation, all games | One query that turns all hourly rows into per-game daily averages and peaks: 90,000 game-days. Phase 2's trend job will do this. |

## Machine

| | |
|---|---|
| CPU | Intel Core i7-10700F @ 2.90 GHz (8 cores / 16 threads) |
| RAM | 16 GB |
| OS | Windows 10 Pro (10.0.19045) |
| Python | 3.13.7 |
| SQLite | 3.50.4 (bundled with Python) |
| Database file | in the Windows temp folder on the system drive |

## Results (2026-12-03)

Three runs in a row, nothing else heavy running. The range is shown, not the best run.

| Check | Target | Measured | Result |
|---|---|---|---|
| Bulk load, 2.12 M rows | < 60 s | 16.6 – 18.0 s (117,000 – 128,000 rows/s) | pass |
| One game's 90-day series (worst of 5 games) | < 50 ms | 5.7 – 8.1 ms | pass |
| As-known-at 90-day series | < 50 ms | 5.8 – 6.8 ms | pass |
| Daily aggregation, 90,000 game-days | < 10 s | 1.66 – 1.81 s | pass |
| Database size | (no target) | 123 MB, 58 bytes per row | |

## Phase 2: scoring (2026-12-04)

Measured on the default demo database: 600 fictional games, 14 simulated days of collection,
192,420 series rows, 79 MB. 565 games have a series and are scored. Three runs each.

| Check | Measured |
|---|---|
| One scoring run in memory (load, market index, features, categories; not stored) | 0.80 – 0.86 s |
| The same for a past date (`as_known=True`) | 0.86 – 0.88 s |
| `mi analyze` from the command line, including Python start-up and storing the run | 1.6 – 2.1 s |
| `mi demo seed` with defaults (simulates 14 days: about 5,200 requests to the in-process fake vendor) | about 59 s |

There was no target for these. They are recorded so that a later slowdown is noticeable.
The scoring run is plain Python with no numpy; at this size it does not need more. It has not
been measured at the first-year scale used above (1,000 games × 90 days), because a run only
reads the last seven weeks of each followed game, and at most 520 games are followed.

## Phase 2: API and dashboard (2026-12-04)

Same demo database as above (600 games). **Single measurements** with `curl` against
`mi serve` on this PC, not averages:

| Request | Time |
|---|---|
| `GET /api/categories/rapid_breakout?limit=2` | 19 ms |
| `GET /api/games?q=llama` | 12 ms |
| `GET /api/overview` (seven lists with sparklines, plus the index) | 122 ms |

Dashboard build output (`npm run build`), as reported by Vite:

| File | Size | Gzipped |
|---|---|---|
| Application code | 312 kB | 96 kB |
| Chart library (loaded only by pages with a chart) | 506 kB | 172 kB |
| Styles | 16 kB | 4.5 kB |

The build takes about one second. The front-end test suite (38 tests) takes about 7 seconds;
the Python suite (173 tests) took between 70 and 150 seconds across runs on this PC, most of it
simulating collection.

## The first measurement failed two targets

The first run of this benchmark, before any tuning, gave:

| Check | Target | First measurement |
|---|---|---|
| Bulk load | < 60 s | **147 s** |
| Daily aggregation | < 10 s | **19.4 s** |

(Two other heavy processes were running during that first run, so those two numbers are worse
than a quiet machine would give. The controlled comparison below is the reliable one.)

### Finding the cause

A controlled test at 300 games (636,000 rows), changing one thing at a time:

| Setup | Load | Aggregation |
|---|---|---|
| As first written: 2 MB page cache, with index `ix_series_current` | 85.2 s | 1.30 s |
| 64 MB page cache, with the index | 32.2 s | 1.44 s |
| 2 MB page cache, **without the index** | 5.8 s | 0.63 s |
| 64 MB page cache, without the index | 5.0 s | 0.38 s |

The cause was one index: `(source, resolution, bucket_start) WHERE is_current = 1`.

* **Why it hurt writes.** The table itself is stored in primary-key order, which starts with
  `game_id`, so one game's rows sit next to each other and writing them touches few pages. The
  index was ordered by *time*, so one game's 2,160 rows landed in 2,160 different places in the
  index. Once the index outgrew the page cache, almost every insert had to read and rewrite a
  different page.
* **Why it hurt the aggregation too.** SQLite chose the index for the query, but the index did
  not contain the player counts, so it had to jump back into the table for every row. A plain
  front-to-back scan of the table is faster.

### What changed

1. **The index was removed** (see the comment in
   [0001_init.sql](../src/marketintel/db/migrations/0001_init.sql)). The primary key already serves every query the
   tool runs, including "recent buckets for every game" (one short range scan per game).
2. **The page cache was raised from SQLite's default 2 MB to 64 MB**
   ([db/connection.py](../src/marketintel/db/connection.py)). This is an upper limit per connection, not memory that is
   reserved.

The lesson recorded here: an index is not free. It speeds up the reads it was designed for and
slows down every write, and whether it helps at all should be measured.

## What these numbers do not show

* **Synthetic data.** The rows come from a formula, not from a provider. Real data has the same
  shape (same columns, same key order), so the storage cost should match, but this has not been
  checked against real data because live collection is not enabled yet.
* **A first load only.** Every row in the benchmark is new. A daily run mostly re-reads buckets it
  already has (the one-day overlap), which takes a different path: compare, then update
  `last_confirmed_at`. That path is covered by correctness tests but has no benchmark.
* **The real daily workload is far smaller.** A normal day writes roughly 120 hot games × 48
  hourly buckets plus 400 warm games × 2 daily points: a few thousand rows, not millions.
  Collection time is dominated by the provider's rate limit (60 requests a minute), not by the
  database.
* **One writer.** SQLite allows one writer at a time. That fits this tool (one collector, read-only
  viewers). It would not fit many concurrent writers
  ([ADR 0001](adr/0001-local-first-sqlite.md) says when to revisit).
* **One machine, one day.** Expect different numbers on other hardware, on a hard disk, or with
  antivirus scanning the folder.
