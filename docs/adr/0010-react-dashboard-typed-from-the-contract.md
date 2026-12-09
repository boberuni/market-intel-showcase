# ADR 0010: A React dashboard, typed from the API contract

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
The tool needs a way to browse its results that is quicker than the command line: lists with
explanations, charts with gaps shown honestly, search and comparison. It runs on one PC with no
budget, and the front end must not be able to disagree with the API about what an answer
looks like.

## Decision
1. **React + TypeScript + Vite + Tailwind CSS + Apache ECharts**, in `web/`. Designed in Figma
   first (`docs/design.md`); the Tailwind theme uses the same token names as the Figma
   variables.
2. **Static build served by the API.** `npm run build` writes `web/dist`; `mi serve` serves it
   next to `/api`. One process, one address, nothing to deploy.
3. **Types are generated, not written.** `scripts/export_openapi.py` exports the API's OpenAPI
   document to `web/openapi.json`; `npm run gen:api` turns it into TypeScript types. A Python
   test fails when the exported file and the API differ.
4. **Little client state.** Pages load what they show from the API each time, through one hook.
   Only the compare list is kept in the browser. No client cache, no state library.
5. **Presentation rules are code, not habit.** Unknown values are formatted as a dash in one
   module; missing buckets become explicit breaks before any chart sees them; API text is
   rendered as text everywhere, including chart tooltips.
6. **The chart library is loaded on demand**, so pages without a chart do not pay for it.

## Alternatives considered
- **Server-rendered HTML templates (Jinja) with a little JavaScript.** Fewer moving parts, but
  charts, expandable rows and comparison need real client code anyway, and a typed front end
  is part of what this project is meant to show.
- **Hand-written TypeScript types.** Faster to start, and guaranteed to drift.
- **A data-fetching library (TanStack Query).** Solves caching and refetching well, which this
  tool barely needs: one user, local API, answers in milliseconds.
- **ESLint**, as the plan said. The current Vite template ships oxlint instead; it covers the
  React and TypeScript rules used here and runs in well under a second.

## Consequences
- Node.js is needed to build the dashboard (not to run it once built, and not for collection).
- Two toolchains to keep green in CI: Python and Node.
- A change to an API answer needs two regeneration commands, and CI says so if they are missed.

## What would change this
A need to use the dashboard from a phone or another machine (then: authentication, HTTPS, a
responsive layout, and the provider's permission to share).
