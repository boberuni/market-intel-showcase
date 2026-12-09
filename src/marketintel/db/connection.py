"""Opening SQLite connections and running explicit transactions.

How it works
------------
* :func:`connect` opens the file with the settings this project relies on:

  - **WAL journal**: readers (health checks, a future API) don't block the writer.
  - **foreign_keys=ON**: SQLite leaves this off by default.
  - **busy_timeout**: wait up to 10 s for another process's lock instead of failing at once.
  - **synchronous=NORMAL**: with WAL, a power cut can lose the last commit but can never corrupt the file.
  - **cache_size=64 MB**: SQLite's default page cache is only 2 MB, which is too small once the
    database holds millions of rows. This is an upper limit per connection, not a reservation.

* Python's ``sqlite3`` module normally opens transactions implicitly, which makes it hard to
  reason about. We turn that off (``isolation_level=None``) and use :func:`transaction` everywhere.
  A write is therefore either fully committed or fully rolled back, never half-written.
* ``BEGIN IMMEDIATE`` takes the write lock *at the start*. Two processes trying to reserve the
  last request of today's budget therefore queue up instead of both reading "1 left" (see
  ``http/budget.py``).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def connect(path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    """Open a connection with the project's standard pragmas."""
    if readonly:
        uri = f"file:{Path(path).as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=10.0)
    else:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA cache_size = -65536")  # negative = size in KiB
    if not readonly:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def transaction(
    conn: sqlite3.Connection, *, immediate: bool = True
) -> Iterator[sqlite3.Connection]:
    """Run a block atomically. Commits on success, rolls back on any exception.

    Nested use is allowed: an inner block becomes a SAVEPOINT, so a failure inside it
    rolls back only the inner part and re-raises.
    """
    if conn.in_transaction:
        conn.execute("SAVEPOINT nested")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK TO nested")
            conn.execute("RELEASE nested")
            raise
        conn.execute("RELEASE nested")
        return

    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
