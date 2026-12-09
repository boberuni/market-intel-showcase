"""Schema migrations: numbered plain-SQL files, applied once each, in order.

How it works
------------
* Migrations live in ``db/migrations/NNNN_name.sql`` and are shipped inside the package.
* ``schema_migrations`` records which versions were applied, plus a SHA-256 checksum of each file.
* A migration that was already applied must never change. If its checksum differs, we stop
  with an error rather than leave the code and the database disagreeing about the schema.
* Each file runs inside one transaction, so a migration that fails part-way leaves no trace.
* A migration may **rebuild a table** (SQLite cannot change a CHECK or a column in place: you
  make a new table, copy the rows, drop the old one and rename). Dropping a table that other
  rows point at is refused while foreign keys are enforced. So enforcement is switched off while
  migrations run, which is the procedure SQLite's own documentation gives, and every link in
  the database is verified with ``PRAGMA foreign_key_check`` before the migration is committed.
  A migration that would leave a dangling reference is rolled back.

Why not Alembic or an ORM? See docs/adr/0004-plain-sql-migrations.md.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from importlib import resources

_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


class MigrationError(RuntimeError):
    """The database schema doesn't match the shipped migrations."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        # Line endings are normalised first: Git may check the same file out with CRLF on
        # Windows and LF elsewhere, and that must not look like "the migration was edited".
        text = self.sql.replace("\r\n", "\n")
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


def available_migrations() -> list[Migration]:
    """All migration files shipped with the package, sorted by version."""
    folder = resources.files("marketintel.db") / "migrations"
    found: list[Migration] = []
    for entry in folder.iterdir():
        match = _NAME.match(entry.name)
        if match:
            found.append(Migration(int(match.group(1)), entry.name, entry.read_text("utf-8")))
    found.sort(key=lambda m: m.version)
    versions = [m.version for m in found]
    if len(set(versions)) != len(versions):
        raise MigrationError(f"duplicate migration versions: {versions}")
    return found


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,"
        " applied_at INTEGER NOT NULL) STRICT"
    )


def current_version(conn: sqlite3.Connection) -> int:
    _ensure_table(conn)
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def migrate(
    conn: sqlite3.Connection, now: int, migrations: list[Migration] | None = None
) -> list[int]:
    """Apply every pending migration. Returns the versions applied (empty if up to date)."""
    _ensure_table(conn)
    todo = migrations if migrations is not None else available_migrations()
    applied = {
        int(r["version"]): str(r["checksum"])
        for r in conn.execute("SELECT version, checksum FROM schema_migrations")
    }
    pending = []
    for m in todo:
        if m.version in applied:
            if applied[m.version] != m.checksum:
                raise MigrationError(
                    f"migration {m.name} was changed after being applied "
                    "(applied migrations are immutable; add a new one instead)"
                )
            continue
        pending.append(m)
    if not pending:
        return []

    # See the module docstring: enforcement off while tables may be rebuilt, links checked
    # before each commit. The pragma only takes effect outside a transaction, which is where
    # we are. Found the hard way: migration 0004 rebuilt `sources` and failed on every database
    # that already had score runs pointing at it.
    enforced = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    conn.execute("PRAGMA foreign_keys = OFF")
    done: list[int] = []
    try:
        for m in pending:
            # executescript() can't be parameterised, so wrap the file in our own BEGIN and
            # commit or roll back by hand.
            script = (
                "BEGIN IMMEDIATE;\n"
                + m.sql
                + "\nINSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES "
                + f"({m.version}, '{m.name}', '{m.checksum}', {int(now)});"
            )
            try:
                conn.executescript(script)
                broken = conn.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    tables = sorted({str(r[0]) for r in broken})
                    raise sqlite3.IntegrityError(
                        f"{len(broken)} row(s) in {', '.join(tables)} would point at nothing"
                    )
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise MigrationError(
                    f"migration {m.name} failed and was rolled back: {exc}"
                ) from exc
            done.append(m.version)
    finally:
        if enforced:
            conn.execute("PRAGMA foreign_keys = ON")
    return done
