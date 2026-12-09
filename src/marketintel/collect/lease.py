"""A lease that stops two collector runs from overlapping.

How it works
------------
Windows Task Scheduler starts ``mi collect --due`` every 15 minutes. A slow run (or a manual
run at the same moment) must not start a second collector writing the same rows and spending
the same budget, so before doing anything the collector takes a **lease**: one row in
``run_leases``.

* **Acquire** runs inside ``BEGIN IMMEDIATE``: read the row; if it's free or expired, write our
  holder id and an expiry time. Only one process can hold SQLite's write lock at a time, so two
  processes can never both win.
* **Heartbeat** pushes the expiry forward while we work: before every request-sized item of
  every job.
* **Expiry** handles crashes. A process that died can't release its lease, but after
  ``ttl_seconds`` without a heartbeat the next run may take it over. The TTL (15 min) is far
  longer than one request with its retries.
* **Losing the lease** can still happen if the PC sleeps mid-run for longer than the TTL. The
  next heartbeat then raises :class:`LeaseHeldError` and the runner stops at once.
* **Release** deletes the row, but only if we still hold it.

Why not a lock file? A lease in the same SQLite file needs no extra OS-specific code, survives
crashes via expiry, and is easy to test with a simulated clock.
"""

from __future__ import annotations

import os
import socket
import sqlite3
import uuid

from marketintel.db.connection import transaction
from marketintel.timeutil import Clock


class LeaseHeldError(RuntimeError):
    """Another live run holds the lease."""


class Lease:
    def __init__(self, conn: sqlite3.Connection, name: str, clock: Clock, ttl_seconds: int) -> None:
        self._conn = conn
        self.name = name
        self._clock = clock
        self._ttl = ttl_seconds
        self.holder = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.held = False

    def acquire(self) -> None:
        now = self._clock.now()
        with transaction(self._conn):
            row = self._conn.execute(
                "SELECT holder, expires_at FROM run_leases WHERE name = ?", (self.name,)
            ).fetchone()
            if row is not None and int(row["expires_at"]) > now and row["holder"] != self.holder:
                raise LeaseHeldError(
                    f"lease {self.name!r} is held by {row['holder']} until {row['expires_at']}"
                )
            self._conn.execute(
                "INSERT INTO run_leases (name, holder, acquired_at, heartbeat_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET holder = excluded.holder,"
                " acquired_at = excluded.acquired_at, heartbeat_at = excluded.heartbeat_at,"
                " expires_at = excluded.expires_at",
                (self.name, self.holder, now, now, now + self._ttl),
            )
        self.held = True

    def heartbeat(self) -> None:
        now = self._clock.now()
        with transaction(self._conn):
            cur = self._conn.execute(
                "UPDATE run_leases SET heartbeat_at = ?, expires_at = ? WHERE name = ? AND holder = ?",
                (now, now + self._ttl, self.name, self.holder),
            )
        if cur.rowcount == 0:
            self.held = False
            raise LeaseHeldError(f"lost lease {self.name!r} (expired and taken over)")

    def release(self) -> None:
        if not self.held:
            return
        with transaction(self._conn):
            self._conn.execute(
                "DELETE FROM run_leases WHERE name = ? AND holder = ?", (self.name, self.holder)
            )
        self.held = False

    def __enter__(self) -> Lease:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
