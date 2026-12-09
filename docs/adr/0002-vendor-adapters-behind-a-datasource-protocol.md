# ADR 0002: Data providers behind a `DataSource` protocol, gated by a recorded permission

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
Third-party trackers offer documented APIs for public game statistics under their own terms.
They differ in ids, field names, limits and coverage, and any of them could change its terms or
shut down. Having access to an API also does not settle what the data may be used for: storing
it long term and computing derived analytics are uses a provider has to agree to.

## Decision
1. **Every provider sits behind an adapter** that implements the `DataSource` protocol in
   `sources/base.py` (`charts`, `top`, `rising`, `search`, `game`, `history`, `compare`,
   `changes`). Adapters return small frozen dataclasses. Missing values are `None`, never 0.
   The collector, database and analytics only ever see those neutral types.
2. **Live collection is off by default and gated in code** (`wiring.check_live_allowed`). A
   real provider is only built when all of these hold: `live_collection_enabled = true`; a
   written permission is recorded in `[permissions.<provider>]` (long-term storage, derived
   analytics, and a reference to the answer); the API key is present in the environment; an
   adapter exists; and the database file is a `live` database (ADR 0005).
3. **A provider's visibility limits are stored as limits, not papered over.** CCUCheck hides
   games for 14 days after it finds them: hidden chart entries are stored as positions with no
   game, and a hidden game's detail request is treated as "not found".

## Alternatives considered
- **Scrape the trackers' websites.** Their terms forbid it and point to the API.
- **Pay for earlier visibility.** Removes the 14-day hide but breaks the $0 budget.
- **Call one provider directly with no interface.** Less code today, but it would tie every
  layer to one vendor's JSON and make the fake vendor (ADR 0005) impossible.

## Consequences
Good:
- Adding or replacing a provider means writing one adapter.
- A provider's quirks (place id vs universe id, string ids, date formats) stay in its adapter.
- The default configuration cannot collect live data.

Bad:
- **Brand-new games are invisible for about two weeks** after the vendor finds them, and its
  rising list ignores games under 100 players. "Early signal" therefore cannot mean "launched
  this week" (see `../methodology.md`).
- We inherit each vendor's accuracy, gaps and history start date, with no SLA.
- Only one real adapter exists (`CCUCheckSource`, also reused for the synthetic source). The
  protocol mirrors its endpoints, so it is unproven as a neutral interface until a second
  provider is added, and it may need to change then.

## Revisit when
- A provider answers a permission request, either way.
- A provider changes its terms, pricing or visibility rules, or shuts down.
- A second adapter is written and the protocol does not fit it cleanly.
