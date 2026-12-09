"""The owner's own word on a game's player count, and which games totals leave out.

How it works
------------
The method can only say a player count *looks* unusual (``analysis/unusual.py``). The owner
often knows more: that a game is botted, or that a flagged game simply has players who idle.
A **count mark** records that knowledge, one per game:

* ``distrust``: do not count this game's players in trusted totals, whether or not the method
  flagged it.
* ``trust``: keep counting it, even though the method flags it.

The mark is an owner record, like a tag verdict. Nothing automatic writes or removes one, and
it wins over the method in both directions.

**Set aside** is the result of the two together: a game is set aside when the owner distrusts
it, or when the method flags it and the owner has not said to trust it. Tag demand is stored
both ways, with every game and without the set-aside ones, so nothing disappears silently.

A mark takes effect on totals at the next scoring run (``mi analyze``, or by itself within
``refresh_minutes``). Pages that show one game read the mark directly, so they change at once.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

MARKS = ("distrust", "trust")
MAX_NOTE_CHARS = 500
UNUSUAL_LABEL = "unusual_count"  # the method's label (analysis/unusual.py)


@dataclass(frozen=True)
class CountMark:
    game_id: int
    mark: str
    note: str
    marked_at: int


def set_mark(
    conn: sqlite3.Connection, game_id: int, mark: str, *, now: int, note: str = ""
) -> None:
    """Record or replace the owner's mark for a game (call inside a transaction)."""
    if mark not in MARKS:
        raise ValueError(f"mark must be one of: {', '.join(MARKS)}")
    text = note.strip()
    if len(text) > MAX_NOTE_CHARS:
        raise ValueError(f"a note can be at most {MAX_NOTE_CHARS} characters")
    conn.execute(
        "INSERT INTO count_marks (game_id, mark, note, marked_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (game_id) DO UPDATE SET mark = excluded.mark, note = excluded.note,"
        " marked_at = excluded.marked_at",
        (game_id, mark, text, now),
    )


def clear_mark(conn: sqlite3.Connection, game_id: int) -> bool:
    """Withdraw the owner's mark. Returns False if there was none."""
    return conn.execute("DELETE FROM count_marks WHERE game_id = ?", (game_id,)).rowcount > 0


def marks(conn: sqlite3.Connection) -> dict[int, CountMark]:
    return {
        int(r[0]): CountMark(int(r[0]), str(r[1]), str(r[2]), int(r[3]))
        for r in conn.execute("SELECT game_id, mark, note, marked_at FROM count_marks")
    }


def get_mark(conn: sqlite3.Connection, game_id: int) -> CountMark | None:
    return marks(conn).get(game_id)


def is_set_aside(flagged: bool, mark: str | None) -> bool:
    """Left out of trusted totals: distrusted by the owner, or flagged and not trusted."""
    return mark == "distrust" or (flagged and mark != "trust")


def set_aside(flagged: Iterable[int], owner: Mapping[int, CountMark]) -> set[int]:
    """Ids of the games to leave out, from the method's flagged ids and the owner's marks."""
    out = {g for g in flagged if is_set_aside(True, owner[g].mark if g in owner else None)}
    out |= {g for g, m in owner.items() if m.mark == "distrust"}
    return out


def shown_labels(labels: Iterable[str], mark: str | None) -> list[str]:
    """A game's labels as the owner should see them, with the mark applied.

    ``trust`` removes the method's ``unusual_count`` label (the owner has overruled it);
    ``distrust`` adds ``count_distrusted``.
    """
    out = [label for label in labels if not (mark == "trust" and label == UNUSUAL_LABEL)]
    if mark == "distrust":
        out.append("count_distrusted")
    return out
