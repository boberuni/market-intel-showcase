"""Versioned series storage, point-in-time queries, game identity and the run lease."""

from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from marketintel.collect.lease import Lease, LeaseHeldError
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.sources.base import (
    GameDetails,
    GameRef,
    ListEntry,
    ListSnapshot,
    Series,
    SeriesPoint,
)
from marketintel.timeutil import HOUR, SimClock

T0 = 1_800_000_000 - (1_800_000_000 % HOUR)


def _series(*values: float | None, start: int = T0) -> Series:
    pts = tuple(
        SeriesPoint(start + i * HOUR, v, None if v is None else int(v) + 5)
        for i, v in enumerate(values)
        if v is not None
    )
    return Series(
        ref=GameRef(place_id=1),
        resolution="hour",
        as_of=None,
        range_from=start,
        range_to=start + len(values) * HOUR,
        points=pts,
    )


def _game(conn: sqlite3.Connection, place: int = 1, source: str = "synthetic") -> int:
    with transaction(conn):
        return repo.resolve_game(conn, GameRef(place_id=place), source=source, via="test", now=T0)


def _rows(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM series_versions").fetchone()[0])


def test_refetching_unchanged_data_creates_no_duplicates(demo_conn: sqlite3.Connection) -> None:
    gid = _game(demo_conn)
    with transaction(demo_conn):
        first = repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 20, 30), T0 + 10)
    with transaction(demo_conn):
        again = repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 20, 30), T0 + 20)
    assert (first.inserted, again.inserted, again.revised, again.confirmed) == (3, 0, 0, 3)
    assert _rows(demo_conn) == 3
    confirmed = demo_conn.execute("SELECT MIN(last_confirmed_at) FROM series_versions").fetchone()[
        0
    ]
    assert confirmed == T0 + 20


def test_a_changed_value_adds_a_version_and_keeps_the_old_one(
    demo_conn: sqlite3.Connection,
) -> None:
    gid = _game(demo_conn)
    with transaction(demo_conn):
        repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 20, 30), T0 + 10)
    with transaction(demo_conn):
        w = repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 25, 30, 40), T0 + 20)
    assert (w.inserted, w.revised, w.confirmed) == (1, 1, 2)
    assert _rows(demo_conn) == 5  # 3 original + 1 revision + 1 new bucket
    current = repo.series_points(demo_conn, gid, "synthetic", "hour")
    assert [p.players_avg for p in current] == [10, 25, 30, 40]


def test_as_known_at_reconstructs_the_past(demo_conn: sqlite3.Connection) -> None:
    """The backtest guarantee: a query 'as of T' sees only what had been ingested by T."""
    gid = _game(demo_conn)
    with transaction(demo_conn):
        repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 20, 30), T0 + 10)
    with transaction(demo_conn):
        repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 25, 30, 40), T0 + 20)
    before = repo.series_points(demo_conn, gid, "synthetic", "hour", as_known_at=T0 + 15)
    assert [p.players_avg for p in before] == [10, 20, 30]
    nothing = repo.series_points(demo_conn, gid, "synthetic", "hour", as_known_at=T0 + 5)
    assert nothing == []
    after = repo.series_points(demo_conn, gid, "synthetic", "hour", as_known_at=T0 + 20)
    assert [p.players_avg for p in after] == [10, 25, 30, 40]


def test_sources_never_overwrite_each_other(demo_conn: sqlite3.Connection) -> None:
    gid = _game(demo_conn)
    with transaction(demo_conn):
        repo.upsert_series(demo_conn, gid, "synthetic", _series(10, 20), T0 + 10)
        repo.upsert_series(demo_conn, gid, "other", _series(11, 21), T0 + 10)
    assert [p.players_avg for p in repo.series_points(demo_conn, gid, "synthetic", "hour")] == [
        10,
        20,
    ]
    assert [p.players_avg for p in repo.series_points(demo_conn, gid, "other", "hour")] == [11, 21]


def test_missing_buckets_are_absent_and_real_zeros_are_kept(demo_conn: sqlite3.Connection) -> None:
    gid = _game(demo_conn)
    with transaction(demo_conn):
        repo.upsert_series(demo_conn, gid, "synthetic", _series(10, None, 0, 30), T0 + 10)
    pts = repo.series_points(demo_conn, gid, "synthetic", "hour")
    assert [p.bucket_start - T0 for p in pts] == [0, 2 * HOUR, 3 * HOUR]  # hour 1 not invented
    assert [p.players_avg for p in pts] == [10, 0, 30]  # an observed 0 is still a 0


def test_one_game_two_ids_resolves_to_one_row(demo_conn: sqlite3.Connection) -> None:
    gid = _game(demo_conn, place=500)
    with transaction(demo_conn):
        same = repo.resolve_game(
            demo_conn,
            GameRef(place_id=500, universe_id=900),
            source="synthetic",
            via="game",
            now=T0 + 1,
        )
        by_universe = repo.resolve_game(
            demo_conn, GameRef(universe_id=900), source="other", via="list", now=T0 + 2
        )
    assert gid == same == by_universe
    sources = demo_conn.execute(
        "SELECT source, first_discovered_at FROM game_sources WHERE game_id = ? ORDER BY source",
        (gid,),
    ).fetchall()
    assert [tuple(r) for r in sources] == [("other", T0 + 2), ("synthetic", T0)]
    g = demo_conn.execute("SELECT * FROM games WHERE game_id = ?", (gid,)).fetchone()
    assert (g["universe_id"], g["first_discovered_at"], g["first_discovered_via"]) == (
        900,
        T0,
        "test",
    )


def test_metadata_is_stored_only_when_it_changes(demo_conn: sqlite3.Connection) -> None:
    gid = _game(demo_conn)
    d = GameDetails(ref=GameRef(place_id=1), as_of=T0, name="Lava Llama Tycoon", category="Tycoon")
    with transaction(demo_conn):
        assert repo.record_metadata(demo_conn, gid, "synthetic", d, T0)
        assert not repo.record_metadata(demo_conn, gid, "synthetic", d, T0 + 1)
        renamed = GameDetails(ref=d.ref, as_of=T0, name="Lava Llama Tycoon 2", category="Tycoon")
        assert repo.record_metadata(demo_conn, gid, "synthetic", renamed, T0 + 2)
    assert demo_conn.execute("SELECT COUNT(*) FROM game_metadata").fetchone()[0] == 2


def test_list_snapshot_keeps_positions_including_hidden_entries(
    demo_conn: sqlite3.Connection,
) -> None:
    snap = ListSnapshot(
        "chart:up-and-coming",
        T0,
        (
            ListEntry(1, GameRef(place_id=7, name="A"), players=100),
            ListEntry(2, None, players=50, extra={"hidden": "recent"}),
        ),
    )
    with transaction(demo_conn):
        ids = repo.record_list(demo_conn, snap, source="synthetic", run_id=None, now=T0)
    assert ids[0] is not None and ids[1] is None
    rows = demo_conn.execute(
        "SELECT position, game_id, extra FROM list_observations ORDER BY position"
    ).fetchall()
    assert rows[1]["game_id"] is None and "recent" in rows[1]["extra"]


def test_coverage_only_grows(demo_conn: sqlite3.Connection) -> None:
    gid = _game(demo_conn)
    with transaction(demo_conn):
        repo.update_coverage(
            demo_conn,
            gid,
            "synthetic",
            "hour",
            fetched_from=100,
            fetched_to=200,
            vendor_gaps=0,
            now=1,
        )
        repo.update_coverage(
            demo_conn,
            gid,
            "synthetic",
            "hour",
            fetched_from=150,
            fetched_to=180,
            vendor_gaps=0,
            now=2,
        )
    cov = repo.get_coverage(demo_conn, gid, "synthetic", "hour")
    assert (cov.covered_from, cov.covered_to) == (100, 200)


def test_nested_transaction_rolls_back_only_the_inner_part(demo_conn: sqlite3.Connection) -> None:
    with transaction(demo_conn):
        outer = repo.resolve_game(
            demo_conn, GameRef(place_id=11), source="synthetic", via="t", now=T0
        )
        with pytest.raises(RuntimeError, match="inner"), transaction(demo_conn):
            repo.resolve_game(demo_conn, GameRef(place_id=12), source="synthetic", via="t", now=T0)
            raise RuntimeError("inner failed")
    places = [r[0] for r in demo_conn.execute("SELECT place_id FROM games ORDER BY place_id")]
    assert places == [11] and outer is not None


def test_a_failed_transaction_leaves_nothing_behind(demo_conn: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(demo_conn):
        repo.resolve_game(demo_conn, GameRef(place_id=13), source="synthetic", via="t", now=T0)
        raise RuntimeError("boom")
    assert demo_conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 0
    assert not demo_conn.in_transaction


# ----------------------------------------------------------------------------- lease


def test_only_one_lease_holder_at_a_time(demo_conn: sqlite3.Connection, clock: SimClock) -> None:
    a = Lease(demo_conn, "collector", clock, ttl_seconds=900)
    b = Lease(demo_conn, "collector", clock, ttl_seconds=900)
    a.acquire()
    with pytest.raises(LeaseHeldError):
        b.acquire()
    a.release()
    b.acquire()
    b.release()


def test_crashed_holder_lease_expires_and_is_taken_over(
    demo_conn: sqlite3.Connection, clock: SimClock
) -> None:
    crashed = Lease(demo_conn, "collector", clock, ttl_seconds=900)
    crashed.acquire()  # ...and never releases
    clock.advance(901)
    fresh = Lease(demo_conn, "collector", clock, ttl_seconds=900)
    fresh.acquire()
    with pytest.raises(LeaseHeldError, match="lost lease"):
        crashed.heartbeat()
    fresh.heartbeat()
    fresh.release()


def test_heartbeat_keeps_a_long_run_alive(demo_conn: sqlite3.Connection, clock: SimClock) -> None:
    a = Lease(demo_conn, "collector", clock, ttl_seconds=900)
    a.acquire()
    for _ in range(5):
        clock.advance(600)
        a.heartbeat()
    with pytest.raises(LeaseHeldError):
        Lease(demo_conn, "collector", clock, ttl_seconds=900).acquire()


def test_a_migration_that_rebuilds_a_table_works_on_a_database_with_data(tmp_path: Path) -> None:
    """A migration that rebuilds a referenced table must work on a database with data.

    SQLite cannot change a CHECK constraint in place, so such a migration copies the table,
    drops the old one and renames the copy. With foreign keys enforced, the DROP fails as soon
    as another table points at it. A fresh database hides that, because nothing points at the
    table yet, so this test starts with a row that references `sources`.
    """
    from marketintel.db.connection import connect
    from marketintel.db.migrate import (
        MigrationError,
        available_migrations,
        current_version,
        migrate,
    )

    conn = connect(tmp_path / "old.db")
    try:
        every = available_migrations()
        migrate(conn, 1, every)
        conn.execute(
            "INSERT OR IGNORE INTO sources (source, kind) VALUES ('synthetic', 'synthetic')"
        )
        conn.execute(
            "INSERT INTO score_runs (source, method_version, params, computed_at, anchor_day,"
            " games_tracked, games_with_series, games_scored, index_days)"
            " VALUES ('synthetic', 'v', '{}', 1, 0, 0, 0, 0, 0)"
        )
        rebuild = dataclasses.replace(
            every[-1],
            version=9998,
            name="9998_rebuild.sql",
            sql=(
                "CREATE TABLE sources_new (source TEXT PRIMARY KEY, kind TEXT NOT NULL"
                " CHECK (kind IN ('synthetic', 'vendor', 'other')), description TEXT) STRICT;"
                " INSERT INTO sources_new SELECT source, kind, description FROM sources;"
                " DROP TABLE sources; ALTER TABLE sources_new RENAME TO sources;"
            ),
        )
        assert migrate(conn, 2, [rebuild]) == [9998]
        kinds = dict(conn.execute("SELECT source, kind FROM sources").fetchall())
        assert kinds["synthetic"] == "synthetic"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1  # enforcement is back on
        with pytest.raises(sqlite3.IntegrityError):  # ...and the old row is still protected
            conn.execute("DELETE FROM sources WHERE source = 'synthetic'")

        # A migration that would leave a dangling reference is refused and leaves no trace.
        bad = dataclasses.replace(
            every[-1], version=9999, name="9999_bad.sql", sql="DELETE FROM sources;"
        )
        with pytest.raises(MigrationError, match="point at nothing"):
            migrate(conn, 3, [bad])
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == len(kinds)
        assert current_version(conn) == 9998
    finally:
        conn.close()
