"""The text a model reads about each MCP tool, in versions that can be compared.

How it works
------------
The tools themselves never change between versions; only these descriptions do. That keeps the
evaluation in ``evals/`` a fair before-and-after test: any change in accuracy comes from what
the model was told, not from different data or different code. A test checks that the tool
names and parameter schemas are identical in both versions.

* ``v1`` is the first draft: one short line per tool, the way tools are often first written.
* ``v2`` was written **before any real evaluation run**, from what a model is likely to get
  wrong with v1: what "current" and "peak" mean, that ``days`` counts back from the newest
  sample (not from today's date), that dates are UTC days, that ``null`` means unknown (not 0),
  that the other tools want the ``game_id`` from ``search_games``, which tool answers which kind
  of question, and that a genre also matches its sub-genres. The owner may revise it after
  reading the real v1 failures; the report records which version was used.

Every word here is sent with every request, so each description stays short.
"""

from __future__ import annotations

V1: dict[str, str] = {
    "search_games": "Search Roblox games by name.",
    "game_history": "Get the player-count history of one game.",
    "top_games": "List the top Roblox games.",
    "compare_games": "Compare several games.",
}

V2: dict[str, str] = {
    "search_games": (
        "Find games by part of their current name (case-insensitive) or by an id "
        "(game_id, universe_id or place_id). Start here: the other tools take the game_id "
        "returned here. current_players is null (unknown, not 0) when the game has no "
        "sample in the last hour."
    ),
    "game_history": (
        "One game's history since sampling began (2026-12-07): first sample time, number of "
        "samples, peak players and when, latest lifetime visits, current players, and one row "
        "per UTC day (average, peak, low; the newest day is partial). Use it for questions "
        "about a date, a game's peak or its visits. days = how many UTC days of daily rows, "
        "counted back from the newest sample. Times are UTC; null means unknown, not 0."
    ),
    "top_games": (
        "Rank games. metric: current = players at the latest sample (at most 1 hour older "
        "than the newest sample in the database); peak = highest single sample; average = "
        "mean of samples. days limits peak/average to the last N days before the newest "
        "sample; omit it for all history. genre also matches sub-genres "
        "('Strategy' includes 'Strategy > Tower Defense'). Ties: lower game_id first."
    ),
    "compare_games": (
        "Side by side for 2-5 game_ids over the same window: current, peak and average "
        "players, samples, latest visits and visits gained in the window. days counts back "
        "from the newest sample; omit it for all history. null means unknown, not 0."
    ),
}

DESCRIPTIONS: dict[str, dict[str, str]] = {"v1": V1, "v2": V2}
