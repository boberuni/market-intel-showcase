"""A tiny, made-up Market Intel database for the MCP server and evaluation tests.

Every game here is fictional and every number is chosen so a test can check it by hand. The
database is built with the project's real migrations (``open_database(..., "live", ...)``).
This showcase's schema stops short of the private tool's per-sample table, so the fixture adds
``player_samples`` itself, exactly as the private migrations define it. Rows are then inserted
directly.

Layout (T0 = 2026-12-07 00:00 UTC; NOW = T0 + 84 h = 2026-12-10 12:00 UTC, the newest sample):

* game 1 "Alpha Tycoon" (``Simulation > Tycoon``), renamed once. A sample every 6 h from T0 to
  NOW (15 samples): players = 100 + 10 * i, except i = 5 (2026-12-08 06:00) which is the peak,
  900. Visits are NULL for i < 2, then 1000 + 100 * i. Its metadata carries a creator name that
  must never come out of the server. A ``ccucheck`` sample of 99,999 must never count.
* game 2 "Beta Defense" (``Strategy > Tower Defense``): same times, players = 500 - 10 * i,
  visits never recorded (all NULL).
* game 3 "Gamma Chess" (``Strategy``, the top level only): same times, always 50 players.
* game 4 "100%_Fun Obby" (``Obby & Platformer``): its last sample is 2 h before NOW, so its
  current players are unknown. Its name has LIKE wildcards in it.
* game 5 "Vendor Only": known only through ``ccucheck``. It must be invisible everywhere.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from marketintel.db.connection import transaction
from marketintel.db.mode import open_database
from marketintel.timeutil import HOUR, parse_iso

T0 = parse_iso("2026-12-07T00:00:00Z") or 0
NOW = T0 + 84 * HOUR
SECRET_CREATOR = "Secret Creator Person"

ALPHA, BETA, GAMMA, STALE, VENDOR_ONLY = 1, 2, 3, 4, 5
UNIVERSE = {ALPHA: 1001, BETA: 1002, GAMMA: 1003, STALE: 1004, VENDOR_ONLY: 1005}
PLACE = {ALPHA: 2001, BETA: 2002, GAMMA: 2003, STALE: 2004, VENDOR_ONLY: 2005}


# The private tool's sample table: one row per game per poll, with the lifetime visit total that
# came in the same answer (NULL = not recorded, never zero).
PLAYER_SAMPLES_DDL = """
CREATE TABLE player_samples (
    source      TEXT    NOT NULL,
    game_id     INTEGER NOT NULL REFERENCES games (game_id),
    observed_at INTEGER NOT NULL,
    players     INTEGER NOT NULL,
    visits      INTEGER,
    PRIMARY KEY (source, game_id, observed_at)
) STRICT, WITHOUT ROWID
"""


def alpha_players(i: int) -> int:
    return 900 if i == 5 else 100 + 10 * i


def _game(conn: sqlite3.Connection, game_id: int, source: str = "roblox") -> None:
    conn.execute(
        "INSERT INTO games (game_id, place_id, universe_id, first_discovered_at,"
        " first_discovered_source, first_discovered_via, tier) VALUES (?, ?, ?, ?, ?, 'chart', 'hot')",
        (game_id, PLACE[game_id], UNIVERSE[game_id], T0, source),
    )


def _meta(
    conn: sqlite3.Connection,
    game_id: int,
    at: int,
    name: str,
    category: str | None,
    *,
    source: str = "roblox",
    creator: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO game_metadata (game_id, source, ingested_at, name, category, creator_name,"
        " creator_type, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (game_id, source, at, name, category, creator, "User" if creator else None, f"h{at}{name}"),
    )


def _sample(
    conn: sqlite3.Connection,
    game_id: int,
    at: int,
    players: int,
    visits: int | None = None,
    source: str = "roblox",
) -> None:
    conn.execute(
        "INSERT INTO player_samples (source, game_id, observed_at, players, visits)"
        " VALUES (?, ?, ?, ?, ?)",
        (source, game_id, at, players, visits),
    )


def build_fixture_db(path: Path) -> Path:
    """Create the fixture database at ``path`` and return the path."""
    conn = open_database(path, "live", T0)
    try:
        with transaction(conn):
            conn.execute(PLAYER_SAMPLES_DDL)
            for game_id in (ALPHA, BETA, GAMMA, STALE):
                _game(conn, game_id)
            _game(conn, VENDOR_ONLY, source="ccucheck")
            # Alpha was renamed: only the newest name counts. The creator must never leak.
            _meta(conn, ALPHA, T0, "Old Alpha", "Simulation > Tycoon", creator=SECRET_CREATOR)
            _meta(conn, ALPHA, T0 + 40 * HOUR, "[UPD] Alpha Tycoon", "Simulation > Tycoon")
            _meta(conn, ALPHA, T0, "Alpha From A Vendor", "Tycoon", source="ccucheck")
            _meta(conn, BETA, T0, "Beta Defense", "Strategy > Tower Defense")
            _meta(conn, GAMMA, T0, "Gamma Chess", "Strategy")
            _meta(conn, STALE, T0, "100%_Fun Obby", "Obby & Platformer")
            _meta(conn, VENDOR_ONLY, T0, "Vendor Only", "Strategy", source="ccucheck")
            for i in range(15):
                at = T0 + i * 6 * HOUR
                _sample(conn, ALPHA, at, alpha_players(i), None if i < 2 else 1000 + 100 * i)
                _sample(conn, BETA, at, 500 - 10 * i)
                _sample(conn, GAMMA, at, 50)
            for at in (T0, T0 + 12 * HOUR, T0 + 24 * HOUR, NOW - 2 * HOUR):
                _sample(conn, STALE, at, 70)
            # Vendor rows: bigger than anything Roblox reported, so a leak would show at once.
            _sample(conn, ALPHA, T0 + HOUR, 99_999, source="ccucheck")
            _sample(conn, VENDOR_ONLY, T0 + HOUR, 77_777, source="ccucheck")
            _sample(conn, VENDOR_ONLY, NOW + HOUR, 77_777, source="ccucheck")
    finally:
        conn.close()
    return path
