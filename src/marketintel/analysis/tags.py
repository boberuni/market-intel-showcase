"""Demand per tag: is a kind of game gaining or losing players, and who holds them?

How it works
------------
Given each game's features and the tags that apply to it, :func:`tag_demand` adds the games of
one tag together (``docs/methodology.md`` section 14):

* **players**: the summed recent players of the tagged games, and their share of all tracked
  players.
* **growth**: damped growth of the *summed* recent window against the *summed* baseline window,
  over the games that have both. Summing first means a tag's growth is about players, not about
  how many of its games happen to be small.
* **growing share**: how many of those games are clearly growing themselves. A tag can grow
  because one giant grew; this number shows whether the rise is broad.
* **new entrants**: tagged games that are new.
* **concentration**: the share held by the three biggest games, and the Herfindahl index (the
  sum of squared shares: near 0 for many equals, 1 for a monopoly).
* **execution**: median likes and the median age of the last update.
* **both ways**: some player counts are not believable (bots, idle players; see
  ``analysis/unusual.py``). The games that were *set aside* for that reason are counted, and
  the tag's players and growth are stored a second time without them (``players_trusted``,
  ``growth_trusted``). The first figures still include every game, so nothing is hidden.

A tag carried by fewer than ``tag_min_games`` tracked games is left out: three games are an
anecdote, not a market.

Everything here inherits the weakness of the tags themselves. Most tags come from words in a
name, so a row of this table is a **hypothesis** about a group whose membership is uncertain.
"""

from __future__ import annotations

import math
import sqlite3
import statistics
from collections.abc import Mapping, Sequence, Set
from dataclasses import astuple, dataclass

from marketintel.analysis.features import Features
from marketintel.analysis.params import MethodParams
from marketintel.timeutil import DAY


@dataclass(frozen=True)
class TagDemand:
    term: str
    games: int
    scored: int
    players: float | None
    players_share: float | None
    growth: float | None
    growth_relative: float | None
    growing_share: float | None
    new_entrants: int
    top3_share: float | None
    hhi: float | None
    median_likes: float | None
    median_update_age_days: float | None
    set_aside_games: int = 0  # tagged games left out of the two figures below
    players_trusted: float | None = None  # players without the set-aside games
    growth_trusted: float | None = None  # growth without them


def _summed_growth(scored: Sequence[Features], params: MethodParams) -> float | None:
    """Damped growth of the summed recent window against the summed baseline window."""
    if len(scored) < params.tag_min_scored:
        return None
    recent = sum(f.recent_mean or 0.0 for f in scored)
    baseline = sum(f.baseline_mean or 0.0 for f in scored)
    return math.log((recent + params.k) / (baseline + params.k))


def tag_demand(
    features: Sequence[Features],
    tags: Mapping[int, Set[str]],
    *,
    now: int,
    params: MethodParams,
    set_aside: Set[int] = frozenset(),
) -> list[TagDemand]:
    """One row per tag with enough games, largest by players first.

    ``set_aside`` holds the games whose player count is not trusted (``gameplay/trust.py``).
    """
    by_game = {f.game_id: f for f in features}
    all_players = sum(f.recent_mean for f in features if f.recent_mean is not None)
    members: dict[str, list[int]] = {}
    for game_id, terms in tags.items():
        for term in terms:
            members.setdefault(term, []).append(game_id)

    out: list[TagDemand] = []
    for term, game_ids in members.items():
        if len(game_ids) < params.tag_min_games:
            continue
        fs = [by_game[g] for g in game_ids if g in by_game]  # tagged games that have a series
        sizes = sorted((f.recent_mean for f in fs if f.recent_mean is not None), reverse=True)
        players = sum(sizes) if sizes else None
        scored = [f for f in fs if f.growth is not None]

        growth = _summed_growth(scored, params)
        growth_relative = growing_share = None
        if growth is not None:
            market = scored[0].growth_market  # the same for every game in one run
            growth_relative = growth - market if market is not None else None
            growing = sum(1 for f in scored if (f.growth or 0.0) > params.held_min_change)
            growing_share = growing / len(scored)

        # The same two totals without the games that were set aside.
        trusted_sizes = [
            f.recent_mean for f in fs if f.recent_mean is not None and f.game_id not in set_aside
        ]
        trusted_scored = [f for f in scored if f.game_id not in set_aside]

        likes = [f.likes_percent for f in fs if f.likes_percent is not None]
        ages = [(now - f.update_at) / DAY for f in fs if f.update_at is not None]
        out.append(
            TagDemand(
                term=term,
                games=len(game_ids),
                scored=len(scored),
                players=players,
                players_share=players / all_players
                if players is not None and all_players
                else None,
                growth=growth,
                growth_relative=growth_relative,
                growing_share=growing_share,
                new_entrants=sum(1 for f in fs if f.is_new),
                top3_share=sum(sizes[:3]) / players if players else None,
                hhi=sum((s / players) ** 2 for s in sizes) if players else None,
                median_likes=statistics.median(likes) if likes else None,
                median_update_age_days=statistics.median(ages) if ages else None,
                set_aside_games=sum(1 for g in game_ids if g in set_aside),
                players_trusted=sum(trusted_sizes) if trusted_sizes else None,
                growth_trusted=_summed_growth(trusted_scored, params),
            )
        )
    return sorted(out, key=lambda d: (-(d.players or 0.0), d.term))


def store_demand(conn: sqlite3.Connection, score_run_id: int, rows: Sequence[TagDemand]) -> None:
    """Store a run's tag demand (call inside the run's transaction)."""
    conn.executemany(
        "INSERT INTO tag_demand (score_run_id, term, games, scored, players, players_share,"
        " growth, growth_relative, growing_share, new_entrants, top3_share, hhi, median_likes,"
        " median_update_age_days, set_aside_games, players_trusted, growth_trusted)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(score_run_id, *astuple(row)) for row in rows],
    )
