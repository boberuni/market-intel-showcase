# Architecture decision records

An ADR is a short note that records one design decision: the situation, what was chosen, what
else was considered, what it costs, and what would make us change our mind. They are written
once and then left alone. If a decision changes, a new ADR replaces the old one and the old
one is marked "Superseded".

ADRs 0001 to 0007 describe Phase 1 (data collection); 0008 to 0010 describe Phase 2 (trend
scores, the API and the dashboard); 0011 describes Phase 3 (gameplay tags, notes, journal); 0012
describes Phase 4 (idea validation); 0013 the check on player counts. Every claim here is
verified on synthetic data only (see ADR 0005).

| ADR | Decision in one line |
|---|---|
| [0001](0001-local-first-sqlite.md) | Store everything in a local SQLite file (WAL, STRICT tables) kept outside OneDrive, with restore-tested backups copied into the synced folder. |
| [0002](0002-vendor-adapters-behind-a-datasource-protocol.md) | Every provider sits behind a `DataSource` adapter, and live collection needs the provider's written permission recorded in settings. |
| [0003](0003-evidence-levels-and-versioned-observations.md) | Label every number with an evidence level, and version stored observations so we can ask "what did we know at time T?". |
| [0004](0004-plain-sql-migrations.md) | Numbered plain-SQL migrations with checksums and typed repository functions; no ORM. |
| [0005](0005-synthetic-world-and-demo-mode.md) | Develop and test against a deterministic synthetic market and a fake vendor, in a demo database that can never mix with live data. |
| [0006](0006-utc-epoch-time.md) | All timestamps are UTC Unix seconds stored as integers; code gets the time from an injected `Clock`. |
| [0007](0007-request-budget-ledger-and-run-lease.md) | Spend the daily request quota through a crash-safe reservation ledger, and stop overlapping runs with a SQLite lease. |
| [0008](0008-derived-scores-and-versioned-method.md) | Trend scores are derived data, stamped with a versioned method, and computed the same way for "now" and for any past date. |
| [0009](0009-local-read-only-api.md) | A FastAPI service bound to this PC only, read-only for collected data, with a generated contract. |
| [0010](0010-react-dashboard-typed-from-the-contract.md) | A React dashboard served by the API, with TypeScript types generated from the API contract. |
| [0011](0011-owner-records-and-ai-outside-the-tool.md) | Machine suggestions keep their evidence level, the owner's decisions always win, and AI help goes through exported packs, never a call from the tool. |
| [0012](0012-ideas-evidence-and-verdicts.md) | Idea validation gathers stored evidence and lists what is unknown; it never rates an idea, and a verdict is saved with the evidence it was given on and never edited. |
| [0013](0013-unusual-player-counts.md) | Flag player counts that look unusual (bots or idle players) without calling them botted, store tag totals both ways, and let the owner's own mark overrule the flag. |

Related documents: [architecture](../architecture.md) · [trend method](../methodology.md) ·
[performance measurements](../performance.md).
