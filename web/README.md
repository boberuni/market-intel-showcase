# Market Intel dashboard

The web front end: React, TypeScript, Vite, Tailwind CSS and Apache ECharts. It only reads from
the local API (`mi serve`); it holds no data of its own. The design it follows is in
[../docs/design.md](../docs/design.md).

## Use it

You need Node.js (LTS). From this folder, in PowerShell:

```powershell
npm install        # once
npm run build      # writes the finished site to web/dist
```

Then, from the project folder, `py -m uv run mi serve` and open <http://localhost:8000>.
`mi serve` serves both the API and the built site, so nothing else needs to run.

## Work on it

Run the API in one terminal (`py -m uv run mi serve`) and the development server in another:

```powershell
npm run dev        # http://localhost:5173, reloads as you edit; /api is passed on to mi serve
```

| Command | What it does |
|---|---|
| `npm test` | Component and page tests (Vitest, in a simulated browser, with a fake API) |
| `npm run lint` | Lint with oxlint (the linter the current Vite template ships with) |
| `npm run typecheck` | Type-check with the TypeScript compiler |
| `npm run build` | Type-check, then build to `dist/` |
| `npm run gen:api` | Regenerate `src/api/schema.d.ts` from `openapi.json` |

## How it is organised

```
src/
  api/          client.ts (every request), schema.d.ts (generated), types.ts (short names)
  lib/          format.ts (numbers and dates), series.ts (gaps, indexing), useApi.ts (loading),
                compareList.ts (the compare list, kept in the browser), useAction.ts (writes),
                categories.ts, meta.ts
  components/   ui.tsx (chips, badges, tiles, buttons), Sparkline, Explanation, GameTable,
                LineChart (loads the chart library on demand), Shell (sidebar and banner),
                GameplayPanels (tags, play notes and predictions on a game page)
  pages/        Overview, CategoryPage, GamePage, TagsPage, SearchPage, ComparePage, WatchlistPage,
                JournalPage, HealthPage
  test/         fixtures.ts (typed fake API answers), setup.ts
```

Three rules the code keeps:

- **Unknown is a dash, never 0.** Every formatter in `lib/format.ts` does this.
- **A missing reading is a gap.** `lib/series.ts` puts an explicit break where buckets are
  missing, so no chart draws a line across data that was never recorded.
- **Text from the API is rendered as text.** Game names come from outside; nothing is ever
  inserted as HTML, including in chart tooltips.

## The API contract

`openapi.json` is the API's own description of its answers, exported by
`py -m uv run python scripts/export_openapi.py`. `schema.d.ts` is generated from it, and a
Python test fails if `openapi.json` no longer matches the API. So the types here cannot drift
from what the server sends.

## A note about OneDrive

`node_modules` holds tens of thousands of small files. This folder is inside OneDrive, which
will try to sync them. Exclude `web/node_modules` from OneDrive sync if that gets in the way;
it can always be rebuilt with `npm install`.
