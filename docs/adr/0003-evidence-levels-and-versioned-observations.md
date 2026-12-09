# ADR 0003: Evidence levels and versioned observations

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
The tool will mix numbers of very different reliability: values a vendor reported, arithmetic
on them, estimates that need an assumption, scores, and opinions. If they look the same on
screen, a guess reads like a fact.

Stored data has a second problem. Providers correct past values, and we back-fill history
after the fact. If a re-fetch overwrites the old value, a later backtest quietly uses numbers
nobody had on the day being tested. That is **look-ahead bias**, and it makes a method look
better than it is.

## Decision
**Evidence levels.** Every number shown or exported carries one of five levels:

| Level | Meaning | Example |
|---|---|---|
| `observed` | as the vendor reported it, with source and `as_of` | an hourly player count |
| `derived` | deterministic arithmetic on observed values | a daily mean, a growth ratio |
| `inferred` | needs a modelling assumption | session length from players and visits |
| `hypothesis` | a score, category or index we defined | "rapid breakout" |
| `opinion` | human or AI judgment | play notes |

**Versioned observations.** Player-count series are stored in `series_versions`, keyed by
`(game_id, source, resolution, bucket_start, ingested_at)`. `repo.upsert_series` applies three
rules:

- a bucket we have never seen is inserted;
- a re-fetched bucket with the same values only gets `last_confirmed_at` updated (no new row);
- a bucket whose value changed keeps its old row (`is_current = 0`) and gains a new version.

"As known at time T" is, per bucket, the version with the latest `ingested_at <= T`
(`repo.series_points(..., as_known_at=T)`).

**Three supporting rules.**
- `source` is part of every time-series key, so two providers can never overwrite each other.
  First discovery is recorded overall (`games`) and per source (`game_sources`).
- Four kinds of time are kept apart: `bucket_start` (when it happened), `provider_as_of` (when
  the vendor says it read the value), `ingested_at` (when we received it) and
  `first_discovered_at` (when we first saw the game).
- **Missing means absent.** A missing bucket is a missing row or `NULL`, never 0. A stored 0
  means the provider reported zero players.

## Alternatives considered
- **Overwrite in place and count revisions** (the first plan). Smallest and simplest, but the
  old value is gone, so as-known-at queries are impossible.
- **Insert a full copy on every fetch.** Simple and complete, but each daily refresh re-reads
  an overlap day, so most rows would be exact duplicates.
- **Keep every raw JSON response.** Maximum fidelity and re-parseable later, but much larger,
  and it stores more vendor data than the permission request describes.

## Consequences
Good:
- Backtests can be honest: only values and games known at the time (see `../methodology.md`).
- Vendor corrections become visible and countable instead of silent.
- Overlapping re-fetches cost no extra rows, so catch-up windows can be generous.
- Two sources can be compared bucket by bucket as a data-quality check.

Bad:
- Queries are harder: "latest only" must filter `is_current = 1`, and as-known-at needs a
  group-by. `is_current` duplicates information and is kept correct only by `upsert_series`.
- As-known-at means what **we** had stored, by our ingest time, at one-second resolution. One
  case drops a value: two different values for the same bucket ingested in the same second
  (the later one wins).
- Only series are versioned this way. Metadata is change-only rows, stat snapshots and list
  positions are insert-only, and a game's `tier` keeps only its current value (no history).
- **Evidence levels are a convention in Phase 1, not a column.** Phase 1 stores only
  `observed` data. Phase 2's `scores` table is planned to carry the level explicitly.

## Revisit when
- Phase 2 stores derived values: add the evidence level and method version to that schema.
- Live data shows how often vendors really revise values (if never, the cost is small anyway).
- A second source goes live and we need rules for which source wins in a combined view.
