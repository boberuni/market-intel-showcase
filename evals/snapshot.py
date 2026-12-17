"""Freeze the live database into one file that an evaluation can read again and again.

How it works
------------
``market.db`` changes every 15 minutes, so an evaluation run against it would compare the
model's answers with expected answers computed a few minutes apart. Instead, both come from one
frozen copy.

* The copy is made with SQLite's **online backup API** from a read-only connection. That copies
  a consistent picture of the database page by page, without stopping the collector: in WAL
  mode a reader never blocks the writer.
* The copy is switched from WAL to the plain rollback journal, so it is a single file that can
  be opened with ``mode=ro`` without any ``-wal``/``-shm`` companions.
* The copy records when it was taken and its newest sample in its own ``db_meta``
  (``eval_snapshot_taken_at``, ``eval_snapshot_data_as_of``), so a report can name both even
  after the file has been renamed. Only the new copy is written; the live database is opened
  read-only.
* The file goes into the data folder (``load_settings().data_dir``), outside OneDrive and
  outside git (``*.db`` is gitignored). Its name carries the UTC time it was made.

Run it with ``py -m uv run python -m evals.snapshot``.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from marketintel.timeutil import SystemClock, to_iso


@dataclass(frozen=True)
class SnapshotInfo:
    path: Path
    made_at: str | None  # when the copy was taken (UTC); None if the file does not say
    data_as_of: str  # the newest Roblox sample inside it: the snapshot's "now"
    sha256: str  # fingerprint, so a report names exactly the file it was scored on


def make_snapshot(source: Path, dest_dir: Path, made_at: int) -> Path:
    """Copy ``source`` into ``dest_dir`` with the backup API; returns the new file's path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = to_iso(made_at).replace("-", "").replace(":", "")  # 20261216T183000Z
    dest = dest_dir / f"eval-snapshot-{stamp}.db"
    if dest.exists():
        raise FileExistsError(f"snapshot already exists: {dest}")
    src = sqlite3.connect(f"file:{source.resolve().as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)  # one consistent copy; the collector keeps writing meanwhile
            out.execute("PRAGMA journal_mode = DELETE")  # a single self-contained file
            newest = out.execute(
                "SELECT MAX(observed_at) FROM player_samples WHERE source = 'roblox'"
            ).fetchone()[0]
            with out:  # one transaction, committed on leaving the block
                out.executemany(
                    "INSERT OR REPLACE INTO db_meta (key, value) VALUES (?, ?)",
                    [
                        ("eval_snapshot_taken_at", to_iso(made_at)),
                        ("eval_snapshot_data_as_of", to_iso(newest)),
                    ],
                )
        finally:
            out.close()
    finally:
        src.close()
    return dest


def describe(path: Path) -> SnapshotInfo:
    """Fingerprint a snapshot and read its "now" (the newest Roblox sample)."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        newest = conn.execute(
            "SELECT MAX(observed_at) FROM player_samples WHERE source = 'roblox'"
        ).fetchone()[0]
        row = conn.execute(
            "SELECT value FROM db_meta WHERE key = 'eval_snapshot_taken_at'"
        ).fetchone()
    finally:
        conn.close()
    return SnapshotInfo(
        path, row[0] if row else _made_at_from_name(path), to_iso(newest), digest.hexdigest()
    )


def _made_at_from_name(path: Path) -> str | None:
    """Older snapshots only carry the time in their name: eval-snapshot-20261216T183000Z.db."""
    match = re.fullmatch(r"eval-snapshot-(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z", path.stem)
    if match is None:
        return None  # renamed, and no db_meta entry: unknown, not guessed
    y, mo, d, h, mi, se = match.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{se}Z"


def main() -> None:
    from evals.secrets import data_dir

    parser = argparse.ArgumentParser(description="Freeze market.db for an evaluation run.")
    parser.add_argument("--source", type=Path, default=None, help="default: <data dir>/market.db")
    args = parser.parse_args()
    folder = data_dir()
    path = make_snapshot(args.source or folder / "market.db", folder, int(SystemClock().now()))
    info = describe(path)
    print(f"snapshot: {info.path}\nmade at: {info.made_at}\ndata as of: {info.data_as_of}")
    print(f"sha256: {info.sha256}")


if __name__ == "__main__":
    main()
