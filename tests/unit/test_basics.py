"""Time helpers, settings, migrations, database modes and catch-up windows."""

from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from marketintel.collect.windows import history_window
from marketintel.config import ConfigError, Permission, load_settings
from marketintel.db.connection import connect
from marketintel.db.migrate import Migration, MigrationError, available_migrations, migrate
from marketintel.db.mode import ModeError, assert_source_allowed, open_database
from marketintel.timeutil import DAY, HOUR, parse_iso, to_iso, utc_day

# ----------------------------------------------------------------------------- time


def test_parse_iso_handles_dates_offsets_and_garbage() -> None:
    assert parse_iso("2026-12-03") == parse_iso("2026-12-03T00:00:00Z")
    assert parse_iso("2026-12-03T02:00:00+02:00") == parse_iso("2026-12-03T00:00:00Z")
    assert parse_iso("2026-12-03T00:00:00") == parse_iso("2026-12-03T00:00:00Z")  # naive = UTC
    assert parse_iso(None) is None
    assert parse_iso("") is None
    assert parse_iso("not a date") is None


def test_utc_day_and_to_iso_round_trip() -> None:
    t = parse_iso("2026-12-03T23:59:59Z")
    assert t is not None
    assert utc_day(t) == "2026-12-03"
    assert utc_day(t + 1) == "2026-12-04"
    assert to_iso(t) == "2026-12-03T23:59:59Z"
    assert to_iso(None) == "-"


# ----------------------------------------------------------------------------- settings


def test_settings_load_and_hide_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MI_CCUCHECK_API_KEY", "cck_super_secret")
    s = load_settings(load_env_file=False)
    assert s.ccucheck_api_key == "cck_super_secret"
    assert "cck_super_secret" not in repr(s)
    assert s.live_collection_enabled is False  # the committed default must stay off
    assert s.provider("ccucheck").ceiling <= s.provider("ccucheck").daily_limit


def test_settings_reject_bad_values(tmp_path: Path) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text(
        '[providers.x]\nbase_url = "u"\ndaily_limit = 10\nceiling = 20\n'
        "per_minute = 1\nhistory_window_days = 1\n"
    )
    with pytest.raises(ConfigError, match="ceiling"):
        load_settings(bad, load_env_file=False)
    bad.write_text(
        '[providers.x]\nbase_url = "u"\ndaily_limit = true\nceiling = 1\n'
        "per_minute = 1\nhistory_window_days = 1\n"
    )
    with pytest.raises(ConfigError, match="integer"):
        load_settings(bad, load_env_file=False)
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "missing.toml", load_env_file=False)


def test_permission_needs_both_uses_and_a_reference() -> None:
    assert not Permission(True, True, "").granted
    assert not Permission(True, False, "email").granted
    assert Permission(True, True, "email 2026-12-10").granted


# ----------------------------------------------------------------------------- migrations


def test_migrations_apply_once_and_are_idempotent(tmp_path: Path) -> None:
    conn = connect(tmp_path / "m.db")
    assert migrate(conn, 0) == [m.version for m in available_migrations()]
    assert migrate(conn, 0) == []
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"series_versions", "budget_reservations", "run_leases", "games"} <= tables
    conn.close()


def test_changed_migration_is_detected(tmp_path: Path) -> None:
    conn = connect(tmp_path / "m.db")
    migrate(conn, 0)
    tampered = [dataclasses.replace(available_migrations()[0], sql="-- edited\n")]
    with pytest.raises(MigrationError, match="changed after being applied"):
        migrate(conn, 0, tampered)
    conn.close()


def test_checksum_ignores_line_endings() -> None:
    unix = Migration(1, "0001_x.sql", "CREATE TABLE t (x INTEGER);\n-- note\n")
    windows = Migration(1, "0001_x.sql", "CREATE TABLE t (x INTEGER);\r\n-- note\r\n")
    assert unix.checksum == windows.checksum


def test_failing_migration_rolls_back_completely(tmp_path: Path) -> None:
    conn = connect(tmp_path / "m.db")
    bad = [Migration(1, "0001_bad.sql", "CREATE TABLE half_done (x INTEGER);\nTHIS IS NOT SQL;")]
    with pytest.raises(MigrationError, match="rolled back"):
        migrate(conn, 0, bad)
    assert (
        conn.execute("SELECT name FROM sqlite_master WHERE name = 'half_done'").fetchone() is None
    )
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0
    conn.close()


def test_strict_tables_reject_wrong_types(demo_conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        demo_conn.execute(
            "INSERT INTO games (place_id, first_discovered_at, first_discovered_source,"
            " first_discovered_via) VALUES ('not-a-number', 0, 's', 'v')"
        )


# ----------------------------------------------------------------------------- modes


def test_demo_and_live_databases_refuse_each_others_sources(tmp_path: Path) -> None:
    demo = open_database(tmp_path / "demo.db", "demo", 0)
    live = open_database(tmp_path / "market.db", "live", 0)
    assert_source_allowed(demo, "synthetic")
    assert_source_allowed(live, "ccucheck")
    with pytest.raises(ModeError):
        assert_source_allowed(demo, "ccucheck")
    with pytest.raises(ModeError):
        assert_source_allowed(live, "synthetic")
    with pytest.raises(ModeError, match="unknown source"):
        assert_source_allowed(live, "somewhere")
    demo.close()
    live.close()
    with pytest.raises(ModeError, match="separate files"):
        open_database(tmp_path / "demo.db", "live", 0)


# ----------------------------------------------------------------------------- windows

NOW = 1_800_000_000


def test_never_fetched_game_gets_a_full_backfill() -> None:
    assert history_window(None, NOW, max_days=30, overlap_days=1).days == 30


def test_daily_fetch_asks_for_two_days() -> None:
    w = history_window(NOW - DAY, NOW, max_days=30, overlap_days=1)
    assert (w.days, w.gap) == (2, None)


def test_five_day_outage_is_one_request_of_six_days() -> None:
    w = history_window(NOW - 5 * DAY + HOUR, NOW, max_days=30, overlap_days=1)
    assert (w.days, w.gap) == (6, None)


def test_outage_longer_than_window_records_a_gap() -> None:
    covered_to = NOW - 40 * DAY
    w = history_window(covered_to, NOW, max_days=30, overlap_days=1)
    assert w.days == 30
    assert w.gap == (covered_to, NOW - 30 * DAY)


def test_exactly_at_window_edge_is_not_a_gap() -> None:
    w = history_window(NOW - 30 * DAY, NOW, max_days=30, overlap_days=1)
    assert (w.days, w.gap) == (30, None)
