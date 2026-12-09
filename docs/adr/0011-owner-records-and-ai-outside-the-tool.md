# ADR 0011: Suggestions and the owner's records are kept apart; AI stays outside the tool

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
Phase 3 adds judgment to a tool that so far only held measurements: what kind of game
something is, what the owner found when playing it, and what the owner expects it to do. Some
of that can be suggested by a machine (a word in a name, a provider's genre, an AI assistant).
Three risks: a weak guess being read as a fact, an automatic process overwriting a human
decision, and provider data reaching an AI service without permission.

## Decision
1. **Every suggested tag keeps its origin and evidence level** (`game_tags`): the provider's
   genre is *observed*, a name keyword is a low-confidence *hypothesis*, a play note and an AI
   suggestion are *opinion*.
2. **The owner's decision is stored separately and always wins** (`tag_decisions`). Re-running
   the suggestions can add or remove suggestions, never a decision. A rejected tag does not
   come back by itself.
3. **An AI suggestion alone never applies.** It is "proposed" until accepted, one at a time.
4. **No AI runs inside the tool.** `mi pack export` writes a JSON evidence pack; the owner gives
   it to an assistant; `mi pack import` validates and stores the answer. This costs nothing and
   keeps data and interpretation in different files.
5. **A pack from live data needs its own recorded permission** (`ai_processing` per provider,
   default off). Permission to store and analyse is not permission to pass excerpts to an AI.
6. **Predictions cannot be backdated**, are checked by the tool and not by the owner, and are
   never dropped when they cannot be checked.
7. **The vocabulary is a file in git** (`config/taxonomy.toml`), versioned, with every stored
   tag recording the version it was made with.
8. **The API's writes stay limited to the owner's own records** (watchlist, tag decisions, play
   notes, predictions), and are refused when the request names another site as its origin.
   This extends ADR 0009, where the watchlist was the only write.

## Alternatives considered
- **Call an AI API from the tool.** Needs a key and a budget, and would send provider data out
  automatically. The pack keeps a human between the data and the model.
- **One `tags` table with a status column.** Simpler, but a re-run of the suggestions and a
  human decision would then fight over the same row.
- **Apply AI suggestions automatically at "high" confidence.** A model's stated confidence is
  not evidence.
- **Taxonomy in the database with an editing screen.** More convenient, but changes would be
  invisible to review and to history.
- **Let the owner mark a prediction right or wrong.** That is how a journal flatters its
  author.

## Consequences
- Tag-level numbers are only as good as mostly name-based tags, and say so on screen.
- Tagging well takes the owner's time (play notes, accepting and rejecting). That is the point:
  it is the part of the research a provider's data cannot do.
- Removing a term from the taxonomy hides its tags without deleting them.

## What would change this
A provider that supplies real mechanic tags (then: a new origin, evidence *observed*), or a
written permission that makes automatic AI tagging acceptable and worth its cost.
