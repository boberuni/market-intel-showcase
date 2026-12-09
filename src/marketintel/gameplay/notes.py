"""Play notes: what the owner found when actually playing a game.

How it works
------------
A play session is a dated note with an optional length and a 1-to-5 rating. It is the one kind
of evidence the data provider cannot supply: first-hand experience. It is always stored and
shown as *opinion*.

Tags picked while writing a note are stored as ``play_note`` suggestions with high confidence
(the owner saw the mechanic with their own eyes). Deleting a note later does not remove those
tags; reject a tag if it turns out to be wrong.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from marketintel.gameplay.tagging import add_source
from marketintel.gameplay.taxonomy import Taxonomy
from marketintel.timeutil import to_iso

MAX_NOTE_CHARS = 4000


def add_session(
    conn: sqlite3.Connection,
    taxonomy: Taxonomy,
    game_id: int,
    *,
    notes: str,
    now: int,
    played_at: int | None = None,
    minutes: int | None = None,
    rating: int | None = None,
    tags: Sequence[str] = (),
) -> int:
    """Store a play note (call inside a transaction). Returns its id."""
    text = notes.strip()
    if not text:
        raise ValueError("a play note needs some text")
    if len(text) > MAX_NOTE_CHARS:
        raise ValueError(f"a play note can be at most {MAX_NOTE_CHARS} characters")
    if rating is not None and not 1 <= rating <= 5:
        raise ValueError("rating must be between 1 and 5")
    if minutes is not None and minutes < 0:
        raise ValueError("minutes cannot be negative")
    when = played_at if played_at is not None else now
    if when > now:
        raise ValueError("a play session cannot be in the future")
    unknown = [t for t in tags if t not in taxonomy]
    if unknown:
        raise ValueError(f"unknown taxonomy term(s): {', '.join(unknown)}")
    cur = conn.execute(
        "INSERT INTO play_sessions (game_id, played_at, minutes, rating, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (game_id, when, minutes, rating, text, now),
    )
    for term in dict.fromkeys(tags):
        add_source(
            conn,
            taxonomy,
            game_id,
            term,
            "play_note",
            confidence="high",
            reason=f"tagged in a play note on {to_iso(when)[:10]}",
            now=now,
        )
    return int(cur.lastrowid or 0)


def list_sessions(conn: sqlite3.Connection, game_id: int) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT session_id, game_id, played_at, minutes, rating, notes, created_at"
            " FROM play_sessions WHERE game_id = ? ORDER BY played_at DESC, session_id DESC",
            (game_id,),
        )
    ]


def delete_session(conn: sqlite3.Connection, session_id: int) -> bool:
    cur = conn.execute("DELETE FROM play_sessions WHERE session_id = ?", (session_id,))
    return cur.rowcount > 0
