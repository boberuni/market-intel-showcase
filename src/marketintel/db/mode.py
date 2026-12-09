"""Database modes: keeping synthetic (demo) data and live provider data strictly apart.

How it works
------------
* Every database file records its **mode** in ``db_meta`` when it is created: ``demo`` or ``live``.
  The mode can never change afterwards.
* A demo database only accepts the ``synthetic`` source. A live database only accepts real
  sources (a vendor). Opening the wrong combination raises :class:`ModeError` *before* any data
  is written.
* The two modes also use different file names (``demo.db`` vs ``market.db``, see
  ``Settings.db_path``). Mixing them would need two mistakes, and each one is caught.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from marketintel.db.connection import connect, transaction
from marketintel.db.migrate import migrate

Mode = Literal["demo", "live"]

# Which kind each known source is. A source missing from this table is refused.
SOURCE_KINDS: dict[str, Literal["synthetic", "vendor"]] = {
    "synthetic": "synthetic",
    "ccucheck": "vendor",
    "bloxscout": "vendor",
}
_MODE_FOR_KIND = {"synthetic": "demo", "vendor": "live"}
# Which source a live database is *read* with is a setting: ``Settings.source_for``.


class ModeError(RuntimeError):
    """Refused: the database mode and the data source don't match."""


def get_mode(conn: sqlite3.Connection) -> Mode | None:
    try:
        row = conn.execute("SELECT value FROM db_meta WHERE key = 'mode'").fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    value = str(row[0])
    if value not in ("demo", "live"):
        raise ModeError(f"database has an unknown mode {value!r}")
    return "demo" if value == "demo" else "live"


def open_database(path: Path, mode: Mode, now: int) -> sqlite3.Connection:
    """Open (creating if needed) a database of the given mode, migrated to the latest schema."""
    conn = connect(path)
    try:
        migrate(conn, now)
        existing = get_mode(conn)
        if existing is None:
            with transaction(conn):
                conn.execute("INSERT INTO db_meta (key, value) VALUES ('mode', ?)", (mode,))
                conn.execute(
                    "INSERT INTO db_meta (key, value) VALUES ('created_at', ?)", (str(now),)
                )
        elif existing != mode:
            raise ModeError(
                f"{path} is a {existing!r} database but was opened as {mode!r}; "
                "demo and live data are kept in separate files on purpose"
            )
        # Every open, not only the first: a database made before a source existed learns of it.
        with transaction(conn):
            for name, kind in SOURCE_KINDS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO sources (source, kind) VALUES (?, ?)", (name, kind)
                )
    except BaseException:
        conn.close()
        raise
    return conn


def assert_source_allowed(conn: sqlite3.Connection, source: str) -> None:
    """Raise :class:`ModeError` unless ``source`` may write into this database."""
    mode = get_mode(conn)
    kind = SOURCE_KINDS.get(source)
    if kind is None:
        raise ModeError(f"unknown source {source!r}")
    if mode is None:
        raise ModeError("database has no mode recorded; open it with open_database()")
    if _MODE_FOR_KIND[kind] != mode:
        raise ModeError(f"source {source!r} ({kind}) may not write into a {mode!r} database")
