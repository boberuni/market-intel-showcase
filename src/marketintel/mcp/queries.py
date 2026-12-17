"""The read-only queries behind the MCP server: plain SQL in, plain dictionaries out.

How it works
------------
* Every function takes an open (read-only) connection and returns JSON-ready dictionaries. No
  function writes, and none is reachable with SQL text from outside: callers pass validated
  numbers and strings, which go into ``?`` placeholders, never into the SQL string itself.
* **Only Roblox's own data.** Every query filters ``source = 'roblox'``. Vendor rows
  (``ccucheck``, ``bloxscout``) never leave this module, because no vendor has allowed its data
  to be read by an AI. Creator names and ids are never selected.
* **"Now" is the newest sample in the database, not the wall clock.** A frozen snapshot then
  answers the same way tomorrow as today, which is what an evaluation needs. Windows such as
  "the last 7 days" count back from that moment.
* **Definitions** (the same ones the tool descriptions give the model):

  - *current players*: the game's latest sample, if it is at most one hour older than the newest
    sample in the database; otherwise unknown (``None``), never 0;
  - *peak players*: the highest single sample (Roblox's "playing now" count at one poll);
  - *average players*: the mean of all samples in the window;
  - *visits*: Roblox's lifetime visit counter at the latest sample that carried one.

* Every list has a hard row cap, so a model cannot ask for the whole table.
* A game counts as known only if it has at least one Roblox sample. A game that only a vendor
  ever reported is answered with "not found", exactly like an id that does not exist.
* Bad input (an empty search, an unknown metric, too few games to compare) raises
  ``ValueError``; an unknown game raises :class:`NotFound`. The server turns both into an error
  result the model can read and correct.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from marketintel.timeutil import DAY, day_start, to_iso, utc_day

SOURCE = "roblox"  # the only source this module will ever read
SQLITE_MAX_INT = 2**63 - 1  # SQLite integers are 64-bit; a longer number cannot be an id
FRESH_SECONDS = 3600  # a latest sample older than this (vs the newest in the db) is not "current"
MAX_LIMIT = 25  # hard cap on rows returned by any list
MAX_DAYS = 60  # raw samples are kept 60 days, so a longer window would silently shrink
MAX_COMPARE = 5

# The newest known name and genre of a game. Metadata rows are versioned (a new row on every
# rename), so "the name" means the latest Roblox row. Creator columns are deliberately absent.
_NAME = (
    "(SELECT m.name FROM game_metadata m WHERE m.game_id = g.game_id AND m.source = 'roblox'"
    " AND m.name IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1)"
)
_GENRE = (
    "(SELECT m.category FROM game_metadata m WHERE m.game_id = g.game_id AND m.source = 'roblox'"
    " AND m.category IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1)"
)


class NotFound(LookupError):
    """The game id is unknown, or has no Roblox data."""


def newest_sample_at(conn: sqlite3.Connection) -> int | None:
    """The time of the newest Roblox sample: the database's "now"."""
    row = conn.execute(
        "SELECT MAX(observed_at) FROM player_samples WHERE source = ?", (SOURCE,)
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _window_start(newest: int, days: int | None) -> int | None:
    return None if days is None else newest - days * DAY


def _latest_sample(conn: sqlite3.Connection, game_id: int) -> tuple[int, int] | None:
    row = conn.execute(
        "SELECT players, observed_at FROM player_samples WHERE source = ? AND game_id = ?"
        " ORDER BY observed_at DESC LIMIT 1",
        (SOURCE, game_id),
    ).fetchone()
    return (int(row[0]), int(row[1])) if row else None


def _latest_visits(conn: sqlite3.Connection, game_id: int) -> int | None:
    row = conn.execute(
        "SELECT visits FROM player_samples WHERE source = ? AND game_id = ? AND visits IS NOT NULL"
        " ORDER BY observed_at DESC LIMIT 1",
        (SOURCE, game_id),
    ).fetchone()
    return int(row[0]) if row else None


def _identity(conn: sqlite3.Connection, game_id: int) -> dict[str, Any]:
    # The EXISTS keeps games that only a vendor reported out of every answer (see "How it works").
    row = conn.execute(
        f"SELECT g.game_id, g.universe_id, g.place_id, {_NAME} AS name, {_GENRE} AS genre"
        " FROM games g WHERE g.game_id = ?"
        " AND EXISTS (SELECT 1 FROM player_samples s WHERE s.source = ? AND s.game_id = g.game_id)",
        (game_id, SOURCE),
    ).fetchone()
    if row is None:
        raise NotFound(f"no game with game_id {game_id} (use search_games to find the game_id)")
    return {
        "game_id": int(row["game_id"]),
        "universe_id": row["universe_id"],
        "place_id": row["place_id"],
        "name": row["name"],
        "genre": row["genre"],
    }


def _current(latest: tuple[int, int] | None, newest: int) -> dict[str, Any]:
    """Current players, or unknown when the game's latest sample is stale."""
    if latest is None:
        return {"current_players": None, "current_at": None, "last_sample_at": None}
    players, at = latest
    fresh = newest - at <= FRESH_SECONDS
    return {
        "current_players": players if fresh else None,
        "current_at": to_iso(at) if fresh else None,
        "last_sample_at": to_iso(at),
    }


def _escape_like(text: str) -> str:
    """Make ``%`` and ``_`` in the user's text match themselves, not "anything"."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_games(conn: sqlite3.Connection, query: str, limit: int = 10) -> dict[str, Any]:
    """Games whose newest name contains ``query`` (case-insensitive), or whose id equals it."""
    text = query.strip()
    if not text:
        raise ValueError("query is empty: give part of a game name, or an id")
    newest = newest_sample_at(conn)
    if newest is None:
        return {"data_as_of": None, "matches": 0, "games": []}
    limit = max(1, min(limit, MAX_LIMIT))
    # Only plain ASCII digits can be an id ("²".isdigit() is True, but int("²") fails), and only
    # a number that fits in SQLite's 64-bit integer. -1 matches no id.
    number = int(text) if text.isascii() and text.isdigit() else -1
    if number > SQLITE_MAX_INT:
        number = -1
    rows = conn.execute(
        f"""
        SELECT g.game_id, {_NAME} AS name FROM games g
        WHERE EXISTS (SELECT 1 FROM player_samples s WHERE s.source = ? AND s.game_id = g.game_id)
          AND ({_NAME} LIKE ? ESCAPE '\\' OR g.game_id = ? OR g.universe_id = ? OR g.place_id = ?)
        """,
        (SOURCE, f"%{_escape_like(text)}%", number, number, number),
    ).fetchall()
    games = []
    for row in rows:
        game = _identity(conn, int(row["game_id"]))
        game.update(_current(_latest_sample(conn, game["game_id"]), newest))
        games.append(game)
    # Most-played first, unknown counts last; game_id breaks ties so the order is stable.
    games.sort(
        key=lambda g: (g["current_players"] is None, -(g["current_players"] or 0), g["game_id"])
    )
    return {"data_as_of": to_iso(newest), "matches": len(games), "games": games[:limit]}


def game_history(conn: sqlite3.Connection, game_id: int, days: int = 14) -> dict[str, Any]:
    """One game's summary since collection began, plus one row per UTC day for the last ``days``."""
    game = _identity(conn, game_id)
    newest = newest_sample_at(conn)
    span = conn.execute(
        "SELECT COUNT(*), MIN(observed_at), MAX(observed_at) FROM player_samples"
        " WHERE source = ? AND game_id = ?",
        (SOURCE, game_id),
    ).fetchone()
    if newest is None or not span[0]:
        raise NotFound(f"game_id {game_id} has no Roblox player samples")
    days = max(1, min(days, MAX_DAYS))
    peak = conn.execute(
        "SELECT players, observed_at FROM player_samples WHERE source = ? AND game_id = ?"
        " ORDER BY players DESC, observed_at ASC LIMIT 1",
        (SOURCE, game_id),
    ).fetchone()
    first_day = day_start(newest) - (days - 1) * DAY
    daily = conn.execute(
        """
        SELECT observed_at - observed_at % 86400 AS day, AVG(players) AS avg_players,
               MAX(players) AS peak_players, MIN(players) AS low_players, COUNT(*) AS samples
        FROM player_samples WHERE source = ? AND game_id = ? AND observed_at >= ?
        GROUP BY day ORDER BY day
        """,
        (SOURCE, game_id, first_day),
    ).fetchall()
    game.update(_current(_latest_sample(conn, game_id), newest))
    game.update(
        {
            "data_as_of": to_iso(newest),
            "first_sample_at": to_iso(int(span[1])),
            "samples": int(span[0]),
            "peak_players": int(peak["players"]),
            "peak_at": to_iso(int(peak["observed_at"])),
            "visits": _latest_visits(conn, game_id),
            "daily": [
                {
                    "date": utc_day(int(r["day"])),
                    "avg_players": round(float(r["avg_players"]), 1),
                    "peak_players": int(r["peak_players"]),
                    "low_players": int(r["low_players"]),
                    "samples": int(r["samples"]),
                    # The newest day is still running, so its numbers can still change.
                    "partial_day": int(r["day"]) == day_start(newest),
                }
                for r in daily
            ],
        }
    )
    return game


METRICS = ("current", "peak", "average")


def top_games(
    conn: sqlite3.Connection,
    metric: str = "current",
    days: int | None = None,
    genre: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Games ranked by current, peak or average players. ``days`` limits peak/average to a window.

    ``current`` always means "now" (see the module docstring), so ``days`` is ignored for it.
    """
    if metric not in METRICS:
        raise ValueError(f"metric must be one of {', '.join(METRICS)}")
    newest = newest_sample_at(conn)
    if newest is None:
        return {"data_as_of": None, "games": []}
    limit = max(1, min(limit, MAX_LIMIT))
    if days is not None:
        days = max(1, min(days, MAX_DAYS))
    # The genre filter picks games once, up front: written inside the sample query it would run
    # its subquery once per sample row (hundreds of thousands of times).
    # "Strategy" also matches its sub-genres ("Strategy > Board & Card Games").
    genre_sql = (
        f" WHERE LOWER({_GENRE}) = LOWER(?) OR LOWER({_GENRE}) LIKE LOWER(?) ESCAPE '\\'"
        if genre
        else ""
    )
    genre_args: tuple[Any, ...] = (
        (genre.strip(), _escape_like(genre.strip()) + " > %") if genre else ()
    )
    pick = f"pick AS (SELECT g.game_id FROM games g{genre_sql})"
    if metric == "current":
        # The latest sample per game, kept only if it is fresh (see the module docstring).
        sql = f"""
            WITH {pick},
            latest AS (
                SELECT game_id, MAX(observed_at) AS at FROM player_samples
                WHERE source = ? AND game_id IN (SELECT game_id FROM pick) GROUP BY game_id)
            SELECT l.game_id, s.players AS value, l.at AS at
            FROM latest l
            JOIN player_samples s ON s.source = ? AND s.game_id = l.game_id AND s.observed_at = l.at
            WHERE l.at >= ?
            ORDER BY value DESC, l.game_id ASC LIMIT ?
        """
        args: tuple[Any, ...] = (*genre_args, SOURCE, SOURCE, newest - FRESH_SECONDS, limit)
    else:
        start = _window_start(newest, days)
        agg = "MAX(s.players)" if metric == "peak" else "AVG(s.players)"
        sql = f"""
            WITH {pick}
            SELECT s.game_id, {agg} AS value, COUNT(*) AS samples
            FROM player_samples s
            WHERE s.source = ? AND s.game_id IN (SELECT game_id FROM pick) AND s.observed_at >= ?
            GROUP BY s.game_id ORDER BY value DESC, s.game_id ASC LIMIT ?
        """
        args = (*genre_args, SOURCE, start if start is not None else 0, limit)
    games = []
    for rank, row in enumerate(conn.execute(sql, args).fetchall(), start=1):
        game = _identity(conn, int(row["game_id"]))
        entry: dict[str, Any] = {"rank": rank, **game}
        if metric == "current":
            entry["current_players"] = int(row["value"])
            entry["current_at"] = to_iso(int(row["at"]))
        elif metric == "peak":
            entry["peak_players"] = int(row["value"])
            entry["samples"] = int(row["samples"])
        else:
            entry["avg_players"] = round(float(row["value"]), 1)
            entry["samples"] = int(row["samples"])
        games.append(entry)
    if metric == "current":
        window = "now (latest sample, at most 1 hour old)"
    else:
        window = "all history" if days is None else f"last {days} days"
    return {
        "data_as_of": to_iso(newest),
        "metric": metric,
        "window": window,
        "genre": genre,
        "games": games,
    }


def compare_games(
    conn: sqlite3.Connection, game_ids: list[int], days: int | None = None
) -> dict[str, Any]:
    """Side-by-side figures for 2 to 5 games over the same window."""
    unique = list(dict.fromkeys(game_ids))
    if not 2 <= len(unique) <= MAX_COMPARE:
        raise ValueError(f"give between 2 and {MAX_COMPARE} different game ids")
    newest = newest_sample_at(conn)
    if newest is None:
        raise NotFound("the database has no Roblox player samples")
    if days is not None:
        days = max(1, min(days, MAX_DAYS))
    start = _window_start(newest, days) or 0
    games = []
    for game_id in unique:
        game = _identity(conn, game_id)
        stats = conn.execute(
            "SELECT COUNT(*) AS n, MAX(players) AS peak, AVG(players) AS avg,"
            " MIN(observed_at) AS first FROM player_samples"
            " WHERE source = ? AND game_id = ? AND observed_at >= ?",
            (SOURCE, game_id, start),
        ).fetchone()
        visits = conn.execute(
            "SELECT MIN(visits) AS lo, MAX(visits) AS hi FROM player_samples"
            " WHERE source = ? AND game_id = ? AND observed_at >= ? AND visits IS NOT NULL",
            (SOURCE, game_id, start),
        ).fetchone()
        game.update(_current(_latest_sample(conn, game_id), newest))
        game.update(
            {
                "samples": int(stats["n"]),
                "peak_players": None if stats["peak"] is None else int(stats["peak"]),
                "avg_players": None if stats["avg"] is None else round(float(stats["avg"]), 1),
                "first_sample_in_window": (
                    None if stats["first"] is None else to_iso(int(stats["first"]))
                ),
                "visits": _latest_visits(conn, game_id),
                # Visits only ever go up, so max - min is the visits gained in the window. Early
                # samples have no visit count (NULL), so the window starts at the first that did.
                "visits_gained": (
                    None if visits["hi"] is None else int(visits["hi"]) - int(visits["lo"])
                ),
            }
        )
        games.append(game)
    return {
        "data_as_of": to_iso(newest),
        "window": "all history" if days is None else f"last {days} days",
        "games": games,
    }
