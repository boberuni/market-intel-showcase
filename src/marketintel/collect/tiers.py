"""Tiering: deciding how closely to follow each game, within the request budget.

How it works
------------
There are far more games than daily requests, so each game gets a tier:

* **hot** (up to ``hot_max``): hourly history every day. Watchlisted games are always hot.
  Then come games with an *early signal*: on a rising list, the Up-and-Coming chart or the
  Top Trending chart in the last 48 h. Then the biggest games by players.
* **warm** (up to ``warm_max``): daily history, 8 games per request (``/compare``).
* **cold**: seen recently but not followed per game. We still see them in lists.
* **dormant**: not seen on any list for ``dormant_after_days``.

A game promoted to hot has no hourly coverage yet, so the next history job back-fills the full
window (30 days) in one request. Tier changes record a human-readable reason.

These rules are a deliberately simple Phase 1 heuristic. Phase 2's trend scores will feed in
here, and the thresholds are config values, not truths.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from marketintel.config import Settings
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.timeutil import DAY, HOUR

SIGNAL_LISTS = ("chart:up-and-coming", "chart:top-trending")


@dataclass(frozen=True)
class TierResult:
    hot: int
    warm: int
    cold: int
    dormant: int
    changed: int


def assign_tiers(conn: sqlite3.Connection, source: str, settings: Settings, now: int) -> TierResult:
    since = now - 48 * HOUR
    rows = conn.execute(
        "SELECT lo.game_id AS game_id,"
        " MAX(CASE WHEN lo.list_kind LIKE 'rising:%:rising' OR lo.list_kind IN (?, ?)"
        "     THEN 1 ELSE 0 END) AS signal,"
        " MAX(lo.players) AS players"
        " FROM list_observations lo"
        " WHERE lo.source = ? AND lo.ingested_at >= ? AND lo.game_id IS NOT NULL"
        " GROUP BY lo.game_id",
        (*SIGNAL_LISTS, source, since),
    ).fetchall()
    recent = {int(r["game_id"]): (int(r["signal"]), int(r["players"] or 0)) for r in rows}
    watched = repo.watched_game_ids(conn)
    seen = {
        int(r[0]): int(r[1])
        for r in conn.execute(
            "SELECT game_id, last_seen_at FROM game_sources WHERE source = ?", (source,)
        )
    }

    def hot_key(gid: int) -> tuple[int, int, int]:
        signal, players = recent.get(gid, (0, 0))
        return (0 if gid in watched else 1, -signal, -players)

    candidates = sorted(set(recent) | watched, key=hot_key)
    hot = [g for g in candidates if g in watched]
    for g in candidates:
        if len(hot) >= settings.hot_max:
            break
        if g not in watched:
            hot.append(g)
    hot_set = set(hot)
    rest = sorted((g for g in recent if g not in hot_set), key=lambda g: -recent[g][1])
    warm_set = set(rest[: settings.warm_max])

    counts = {"hot": 0, "warm": 0, "cold": 0, "dormant": 0}
    changed = 0
    with transaction(conn):
        for gid, last_seen in seen.items():
            if gid in hot_set:
                tier = "hot"
                reason = (
                    "watchlist"
                    if gid in watched
                    else "early signal"
                    if recent.get(gid, (0, 0))[0]
                    else "top by players"
                )
            elif gid in warm_set:
                tier, reason = "warm", "top by players (48 h)"
            elif now - last_seen > settings.dormant_after_days * DAY:
                tier, reason = "dormant", f"not seen for {settings.dormant_after_days}+ days"
            else:
                tier, reason = "cold", "seen recently, not followed"
            counts[tier] += 1
            changed += int(repo.set_tier(conn, gid, tier, reason, now))
    return TierResult(counts["hot"], counts["warm"], counts["cold"], counts["dormant"], changed)
