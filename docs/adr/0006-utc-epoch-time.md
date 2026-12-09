# ADR 0006: Time as UTC epoch integers, with an injected `Clock`

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
Almost everything in this tool is about time: hourly buckets, daily quotas that reset on a UTC
day, catch-up windows after an outage, leases that expire. Providers send ISO-8601 text in a
few variants. The PC runs in a local time zone with daylight saving. Many of the behaviours
worth testing ("what happens after a 5-day outage?") would take days to test against a real
clock.

## Decision
**One representation.** Every timestamp, in the database and in code, is an `INTEGER` number
of seconds since 1970-01-01 UTC.
- Provider text is parsed once, at the edge (`timeutil.parse_iso`). A value with no time zone
  is treated as UTC. An unparseable value becomes `None`, never a made-up time.
- Timestamps are turned back into text only for display (`timeutil.to_iso`).

**One source of "now".** Code never asks the operating system for the time directly. It
receives a `Clock` (a small protocol with `now()` and `sleep()`):
- `SystemClock` is the real clock, used in production.
- `SimClock` only moves when told to, and `sleep()` advances it instantly. Tests and
  `mi demo seed` use it.

One deliberate exception: the budget tables key on `utc_day`, a `'YYYY-MM-DD'` text label
derived from the epoch value, because the quota is defined per calendar day.

## Alternatives considered
- **ISO-8601 text columns.** Readable in any database browser. Larger, slower to compare, and
  several valid spellings of the same instant can sort differently.
- **Time-zone-aware `datetime` objects everywhere.** Expressive, but they must be converted at
  every database call, and one naive `datetime` slipping in causes hard-to-see bugs.
- **Milliseconds.** More precision than a 10-minute bucket needs.
- **Patching the clock in tests** (for example with a library that freezes time). No
  production code changes, but it patches global state, and the dependency on time stays
  hidden instead of appearing in function signatures.

## Consequences
Good:
- Integers sort, compare and index cheaply, and bucket arithmetic is plain integer maths.
- No time-zone or daylight-saving bugs are possible in stored data.
- Tests are deterministic. An outage, a lease expiry or a day rollover is a one-line test.
- The demo simulates days of collection in seconds.

Bad:
- **Raw rows are not human-readable.** You need `datetime(x, 'unixepoch')` in SQL or `to_iso`.
- **One-second resolution.** Two events in the same second share a timestamp. This matters
  because `ingested_at` is part of several keys: a second snapshot of the same list in the
  same second would be ignored, and same-second series revisions collapse (ADR 0003).
- More plumbing: any function that needs the time takes `now` or a clock as an argument.
- It is a discipline, not a guarantee. Nothing stops new code calling `time.time()`; only
  review or a lint rule would catch it.
- A UTC day matches no player's local day. Evening peaks in the Americas straddle UTC
  midnight, so "daily" figures split one evening across two days. This is consistent, which is
  what comparisons need, but it is not how a player would describe a day.
- `SimClock` does not model how long code really takes to run, so timing bugs that depend on
  real elapsed time are not covered.
- We assume the provider's quota day is the UTC day. The plan says to confirm this against
  the live API; it has not been confirmed.

## Revisit when
- Sub-second ordering starts to matter (for example parallel collectors).
- A provider's quota turns out to reset at some other time than 00:00 UTC.
- Analysis needs local-time features. Derive them at query time; do not change what is stored.
