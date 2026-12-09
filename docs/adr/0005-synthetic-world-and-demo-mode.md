# ADR 0005: Synthetic world, fake vendor and a strictly separate demo mode

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
Live collection is blocked until a provider gives written permission (ADR 0002). Development,
tests, CI and a portfolio demo still need realistic data, with no network, no API key and no
vendor data in the repository. Phase 2's trend detection also needs data where the right
answer is known, so that a score can be measured instead of admired.

## Decision
**A deterministic synthetic market** (`demo/world.py`). A seed produces fictional games, each
with one planted pattern: flat, breakout, sustained growth, spike, update bump, decline,
resurgence, tiny-but-rising or new launch. An hourly value is
`level x time-of-day x weekend x noise`. About 2 % of hours and a few whole days are missing
(`None`, never 0). Values come from a stateless hash, so the same seed always gives the same
world. Place ids start at 9,100,000,000 so they cannot be mistaken for real games.

**A fake vendor** (`demo/fake_vendor.py`). It is an in-process HTTP handler that answers in the
shape of CCUCheck's documented API, including its rules: daily and per-minute limits with 429
responses, the history window, and the 14-day hiding of newly found games. Tests can inject
faults (5xx, 429, 401, timeouts, malformed JSON). The **real** HTTP client and the **real**
CCUCheck adapter run against it, and the rows are tagged with source `synthetic`.

**Ground truth.** `mi demo seed` writes each game's planted pattern and parameters to
`synthetic_truth`, then simulates days of collection with a simulated clock (ADR 0006).

**Strict separation of demo and live data** (`db/mode.py`):
- Each database file records its mode (`demo` or `live`) in `db_meta` when it is created.
- Opening a file as the other mode is refused.
- A demo database accepts only the `synthetic` source; a live database accepts only vendor
  sources; an unknown source is refused. The check runs before any collection write.
- The two modes use different files (`demo.db`, `market.db`) and separate backup folders.

## Alternatives considered
- **Recorded real responses.** The most realistic test data, but it is vendor data in git,
  which we have no permission for.
- **A synthetic adapter at the `DataSource` level** (the first plan). Simpler, but it would
  skip the HTTP client, retries, budget and JSON parsing, which is where most bugs live.
- **One database with an `is_synthetic` column.** A single forgotten `WHERE` would mix fake
  and real numbers in a report.
- **Per-test mocks only.** No end-to-end run and nothing to demo.
- **Wait for permission.** Blocks all progress on an answer we do not control.

## Consequences
Good:
- The whole pipeline runs offline and repeatably, on any machine and in CI.
- Error handling is proven by injected faults, not assumed.
- Phase 2 gets labelled data to measure detection against from its first day.
- The repository holds no vendor data and no credentials.
- The demo also shows the vendor's limits (hidden new games, quotas), not an idealised feed.

Bad:
- **The fake vendor encodes our reading of the documentation.** It has never been compared
  with the live API. If the real API differs (a field name, what the rate-limit headers mean,
  an error body), every test still passes and the first live run finds out.
- **Synthetic patterns are simple.** Smooth curves with tidy noise are easier than real
  series. Good results on this data show that the code does what the method says. They do
  not show that the method works on Roblox.
- The same author designs both the planted patterns and the detector, which invites building
  a detector that fits the generator.
- The fake vendor is a second thing to maintain whenever the real API changes.
- Mode separation is enforced by application code, not by a database constraint. Editing
  `db_meta` by hand would defeat it.
- `synthetic_truth` exists (empty) in live databases, because both modes share one schema.

## Revisit when
- Permission arrives: compare the first live responses with the fake vendor, field by field,
  before trusting any live run.
- A second vendor adapter is written and needs its own fake.
- Phase 2 detection passes on synthetic data too easily (then add harder, messier patterns).
- The demo is ever hosted publicly, which changes what "contains no vendor data" must guarantee.
