"""Backups that are proven by restoring them.

How it works
------------
* **Create** uses SQLite's online backup API (``Connection.backup``). It copies a consistent
  snapshot even while the collector is writing, unlike copying the file, which can capture a
  half-written state. The copy goes to ``backups/<mode>/`` in the project folder, which OneDrive
  syncs. A JSON manifest next to it records the schema version and row counts per table.
* **Verify** is the part that makes a backup trustworthy. It **restores** the backup into a
  temporary file, then checks:

  1. ``PRAGMA integrity_check`` returns ``ok``;
  2. the schema version equals the manifest's;
  3. every table's row count equals the manifest's.

  The result is stored in the ``backups`` table and shown by ``mi health``.
* **Restore** copies a verified backup over a target path, refusing to overwrite an existing
  database unless forced.
* Old backups beyond ``backup_keep`` are pruned, oldest first.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from marketintel.db.connection import connect, transaction
from marketintel.db.mode import get_mode
from marketintel.timeutil import Clock, to_iso


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    problems: list[str]


def _tables(conn: sqlite3.Connection) -> list[str]:
    return [
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            " ORDER BY name"
        )
    ]


def row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
        for t in _tables(conn)
        if t != "backups"
    }


def create_backup(conn: sqlite3.Connection, backup_root: Path, clock: Clock, keep: int) -> Path:
    mode = get_mode(conn) or "unknown"
    folder = backup_root / mode
    folder.mkdir(parents=True, exist_ok=True)
    stamp = to_iso(clock.now()).replace(":", "").replace("-", "")
    dest = folder / f"market-{mode}-{stamp}.db"
    target = sqlite3.connect(str(dest))
    try:
        conn.backup(target)
        # Count from the copy itself: the collector may keep writing to the live file meanwhile,
        # and the manifest must describe exactly what the backup contains.
        counts = row_counts(target)
        version = current_version_readonly(target)
    finally:
        target.close()
    manifest = {
        "created_at": clock.now(),
        "schema_version": version,
        "row_counts": counts,
        "mode": mode,
    }
    dest.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    with transaction(conn):
        conn.execute(
            "INSERT INTO backups (path, created_at, schema_ver, row_counts) VALUES (?, ?, ?, ?)",
            (str(dest), clock.now(), version, json.dumps(counts)),
        )
    prune(folder, keep)
    return dest


def prune(folder: Path, keep: int) -> list[Path]:
    backups = sorted(folder.glob("market-*.db"))
    removed = backups[:-keep] if keep > 0 else []
    for old in removed:
        old.unlink(missing_ok=True)
        old.with_suffix(".json").unlink(missing_ok=True)
    return removed


def verify_backup(backup: Path) -> VerifyResult:
    """Restore ``backup`` into a temporary file and check it against its manifest."""
    problems: list[str] = []
    manifest_path = backup.with_suffix(".json")
    if not backup.exists():
        return VerifyResult(False, [f"backup file missing: {backup}"])
    if not manifest_path.exists():
        return VerifyResult(False, [f"manifest missing: {manifest_path}"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        restored = Path(tmp) / "restored.db"
        try:
            restore_backup(backup, restored, force=True)
            conn = connect(restored, readonly=True)
        except (sqlite3.DatabaseError, OSError) as exc:
            return VerifyResult(False, [f"restore failed: {exc}"])
        try:
            try:
                integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
            except sqlite3.DatabaseError as exc:
                integrity = f"error: {exc}"
            if integrity != "ok":
                problems.append(f"integrity_check: {integrity}")
            else:
                version = current_version_readonly(conn)
                if version != manifest["schema_version"]:
                    problems.append(f"schema v{version} != manifest v{manifest['schema_version']}")
                counts = row_counts(conn)
                for table, expected in manifest["row_counts"].items():
                    if counts.get(table) != expected:
                        problems.append(f"{table}: {counts.get(table)} rows, expected {expected}")
        finally:
            conn.close()
    return VerifyResult(not problems, problems)


def current_version_readonly(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def record_verification(
    conn: sqlite3.Connection, backup: Path, result: VerifyResult, now: int
) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE backups SET verified_at = ?, verify_ok = ? WHERE path = ?",
            (now, 1 if result.ok else 0, str(backup)),
        )


def restore_backup(backup: Path, target: Path, *, force: bool = False) -> None:
    if target.exists() and not force:
        raise FileExistsError(f"{target} exists; refusing to overwrite without --force")
    target.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    shutil.copyfile(backup, target)


def latest_backup(backup_root: Path, mode: str) -> Path | None:
    found = sorted((backup_root / mode).glob("market-*.db"))
    return found[-1] if found else None
