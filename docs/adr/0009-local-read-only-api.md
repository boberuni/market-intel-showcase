# ADR 0009: A local FastAPI service, read-only for collected data

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
The dashboard needs data in the browser. The tool is private, runs on one PC, and has a $0
budget. The data must not be exposed to the network, and viewing must never be able to damage
what the collector stored.

## Decision
1. **FastAPI, bound to 127.0.0.1**, started by `mi serve`. No login, because the service is not
   reachable from another machine. Requests with a foreign `Host` header are refused
   (protection against DNS rebinding), and only the local development page is allowed as a
   cross-origin caller.
2. **Reads open SQLite in read-only mode**, one connection per request. WAL (ADR 0001) lets
   them run while the collector writes.
3. **The only writes are the watchlist** (`PUT` and `DELETE`). The watchlist is the owner's own
   list, not collected data. Both methods trigger a browser preflight, which the cross-origin
   rule blocks for any other site.
4. **The contract is generated.** pydantic models in `api/schemas.py` produce the OpenAPI
   document; the dashboard's types follow it.
5. **Exports carry their provenance**: every CSV and Markdown export starts with the source,
   the data mode (demo or live), the method version and the "hypotheses, tracked games only"
   caveat.
6. **The same process serves the built dashboard** from `web/dist` when it exists.

## Alternatives considered
- **Let the dashboard read SQLite directly** (for example through WebAssembly). No server, but
  the SQL and the rules would be duplicated in TypeScript, and the browser would need the
  database file.
- **Static JSON files written by `mi analyze`.** Simplest hosting, but no search, no per-game
  series on demand, and no watchlist.
- **Flask or the standard library's `http.server`.** Fewer dependencies, but no generated
  contract and no validation of answers.

## Consequences
- The frontend and backend can be developed and tested apart, against a documented contract.
- Three more dependencies (FastAPI, pydantic, uvicorn), all free and open source.
- The collector never imports the web framework: `mi serve` loads it only when asked.

## What would change this
Sharing the dashboard with another person or machine. That would need authentication, HTTPS,
and the data provider's permission for sharing, which has not been requested.
