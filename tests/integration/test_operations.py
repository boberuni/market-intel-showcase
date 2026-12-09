"""Backups, health report, the live-collection gate, the CLI and the synthetic world."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest

from marketintel.backup import create_backup, prune, restore_backup, verify_backup
from marketintel.cli import main
from marketintel.collect.runner import run_collection
from marketintel.config import Permission, Settings
from marketintel.demo.seed import seed_demo
from marketintel.demo.world import PATTERNS, World
from marketintel.health import build_report, format_report
from marketintel.timeutil import DAY, HOUR, MINUTE, SimClock
from marketintel.wiring import (
    Collector,
    LiveCollectionRefusedError,
    build_collector,
    check_live_allowed,
)

from ..conftest import START


def _collect_a_day(c: Collector, clock: SimClock) -> None:
    """23 simulated hours, so the clock is still on the same UTC day (budget not yet reset)."""
    end = clock.now() + 23 * HOUR
    while clock.now() < end:
        run_collection(c.conn, c.ctx, c.budget, requests_counter=lambda: c.client.requests_sent)
        clock.advance(15 * MINUTE)


# ----------------------------------------------------------------------------- backups


def test_backup_round_trip_verifies_and_restores(
    collector: Collector, clock: SimClock, settings: Settings, tmp_path: Path
) -> None:
    _collect_a_day(collector, clock)
    dest = create_backup(collector.conn, settings.backup_dir, clock, keep=7)
    manifest = json.loads(dest.with_suffix(".json").read_text(encoding="utf-8"))
    assert manifest["row_counts"]["series_versions"] > 0
    result = verify_backup(dest)
    assert result.ok, result.problems

    target = tmp_path / "restored.db"
    restore_backup(dest, target)
    with pytest.raises(FileExistsError):
        restore_backup(dest, target)  # never overwrite silently
    restored = sqlite3.connect(target)
    n = restored.execute("SELECT COUNT(*) FROM series_versions").fetchone()[0]
    restored.close()
    assert n == manifest["row_counts"]["series_versions"]


def test_verify_detects_a_corrupt_file(
    collector: Collector, clock: SimClock, settings: Settings
) -> None:
    _collect_a_day(collector, clock)
    dest = create_backup(collector.conn, settings.backup_dir, clock, keep=7)
    data = bytearray(dest.read_bytes())
    mid = len(data) // 2
    data[mid : mid + 4096] = b"\xff" * 4096  # trash a few pages in the middle
    dest.write_bytes(bytes(data))
    result = verify_backup(dest)
    assert not result.ok


def test_verify_detects_a_manifest_mismatch(
    collector: Collector, clock: SimClock, settings: Settings
) -> None:
    _collect_a_day(collector, clock)
    dest = create_backup(collector.conn, settings.backup_dir, clock, keep=7)
    mpath = dest.with_suffix(".json")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    manifest["row_counts"]["games"] += 1
    mpath.write_text(json.dumps(manifest), encoding="utf-8")
    result = verify_backup(dest)
    assert not result.ok and any("games" in p for p in result.problems)
    mpath.unlink()
    assert not verify_backup(dest).ok


def test_prune_keeps_the_newest(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"market-demo-2026120{i}.db").write_bytes(b"x")
        (tmp_path / f"market-demo-2026120{i}.json").write_text("{}")
    removed = prune(tmp_path, keep=2)
    assert len(removed) == 3
    assert sorted(p.name for p in tmp_path.glob("*.db")) == [
        "market-demo-20261203.db",
        "market-demo-20261204.db",
    ]


# ----------------------------------------------------------------------------- health


def test_health_reports_jobs_budget_and_missing_backup(
    collector: Collector, clock: SimClock, settings: Settings
) -> None:
    _collect_a_day(collector, clock)
    r = build_report(collector.conn, settings, "synthetic", clock.now())
    assert r.mode == "demo" and r.games_total > 0 and r.series_rows > 0
    assert not any(j.overdue for j in r.jobs)
    assert r.budget_used > 0 and r.budget_used <= r.budget_ceiling
    assert any("no backup" in p for p in r.problems)
    text = format_report(r)
    assert "Budget today" in text and "hot_history" in text

    create_backup(collector.conn, settings.backup_dir, clock, keep=7)
    r2 = build_report(collector.conn, settings, "synthetic", clock.now())
    assert not any("no backup" in p for p in r2.problems)


def test_health_counts_followed_games_that_have_no_history(
    collector: Collector, clock: SimClock, settings: Settings
) -> None:
    run_collection(
        collector.conn, collector.ctx, collector.budget, only=["charts", "rising", "top", "tiering"]
    )
    fresh = build_report(collector.conn, settings, "synthetic", clock.now())
    assert fresh.stale_coverage == 0  # just promoted: the hourly history job gets to them
    clock.advance(4 * HOUR)  # ...but four hours later with still no history, it is a problem
    late = build_report(collector.conn, settings, "synthetic", clock.now())
    assert late.stale_coverage == late.tiers["hot"] + late.tiers.get("warm", 0)
    assert any("coverage" in p for p in late.problems)


def test_health_flags_overdue_jobs(
    collector: Collector, clock: SimClock, settings: Settings
) -> None:
    _collect_a_day(collector, clock)
    clock.advance(3 * DAY)
    r = build_report(collector.conn, settings, "synthetic", clock.now())
    assert any(j.overdue for j in r.jobs)
    assert r.problems


# ----------------------------------------------------------------------------- live gate


def test_live_collection_is_refused_by_default(settings: Settings) -> None:
    with pytest.raises(LiveCollectionRefusedError) as info:
        check_live_allowed(settings, "ccucheck")
    msg = str(info.value)
    assert "live_collection_enabled" in msg
    assert "permission" in msg
    assert "MI_CCUCHECK_API_KEY" in msg
    with pytest.raises(LiveCollectionRefusedError):
        build_collector(settings, SimClock(START), "ccucheck")
    assert not settings.db_path("live").exists()  # refused before any file was created


def test_every_gate_condition_is_required(settings: Settings) -> None:
    ok = dataclasses.replace(
        settings,
        live_collection_enabled=True,
        permissions={
            **settings.permissions,
            "ccucheck": Permission(True, True, "email 2026-12-10"),
        },
        ccucheck_api_key="cck_test",
    )
    check_live_allowed(ok, "ccucheck")  # all present: allowed
    for missing in (
        {"live_collection_enabled": False},
        {"permissions": {"ccucheck": Permission(True, True, "")}},
        {"ccucheck_api_key": None},
    ):
        with pytest.raises(LiveCollectionRefusedError):
            check_live_allowed(dataclasses.replace(ok, **missing), "ccucheck")


# ----------------------------------------------------------------------------- CLI


def test_cli_refuses_live_collection(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["collect", "--source", "ccucheck"]) == 2
    assert "live collection refused" in capsys.readouterr().err


def test_cli_demo_seed_collect_health_backup(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["demo", "seed", "--games", "40", "--days", "1"]) == 0
    assert main(["demo", "seed", "--games", "40", "--days", "1"]) == 2  # exists, no --force
    capsys.readouterr()
    assert main(["collect", "--dry-run"]) == 0
    assert "nothing sent" in capsys.readouterr().out
    assert main(["health"]) == 0
    assert "Market Intel health" in capsys.readouterr().out
    assert main(["backup", "create"]) == 0
    assert "Restore-verified: ok" in capsys.readouterr().out
    assert main(["backup", "verify"]) == 0


def test_cli_watch_game_collect_and_restore(
    capsys: pytest.CaptureFixture[str], settings: Settings, tmp_path: Path
) -> None:
    assert main(["demo", "seed", "--games", "40", "--days", "1", "--verbose"]) == 0
    db = sqlite3.connect(settings.db_path("demo"))
    place = db.execute("SELECT place_id FROM games WHERE tier = 'hot' LIMIT 1").fetchone()[0]
    db.close()
    capsys.readouterr()

    assert main(["game", str(place), "--tail", "2"]) == 0
    out = capsys.readouterr().out
    assert "hour series (current)" in out and "synthetic ground truth" in out
    assert main(["game", str(place), "--as-of", "2000-01-01"]) == 0
    assert "no hour series (as known at 2000-01-01T00:00:00Z)" in capsys.readouterr().out
    assert main(["game", "123"]) == 1  # unknown game

    assert main(["watch", "add", str(place), "--note", "looks promising"]) == 0
    assert main(["watch", "list"]) == 0
    assert str(place) in capsys.readouterr().out
    assert main(["watch", "remove", str(place)]) == 0
    assert main(["watch", "add", "123"]) == 1

    assert main(["collect", "--job", "charts"]) == 0
    assert "charts" in capsys.readouterr().out

    assert main(["backup", "verify"]) == 1  # no backup yet
    assert main(["backup", "create"]) == 0
    backup = capsys.readouterr().out.split("Backup: ")[1].splitlines()[0].strip()
    target = tmp_path / "restore" / "copy.db"
    assert main(["backup", "restore", backup, "--to", str(target)]) == 0
    assert target.exists()
    assert main(["backup", "restore", backup, "--to", str(target)]) == 2  # refuses to overwrite
    assert main(["backup", "restore", backup, "--to", str(target), "--force"]) == 0


def test_cli_init_creates_an_empty_live_database_but_collects_nothing(
    capsys: pytest.CaptureFixture[str], settings: Settings
) -> None:
    assert main(["init", "--db", "live"]) == 0
    assert settings.db_path("live").exists()
    assert main(["health", "--db", "live", "--strict"]) == 1  # nothing has ever run
    assert main(["collect", "--source", "ccucheck"]) == 2
    db = sqlite3.connect(settings.db_path("live"))
    assert db.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0] == 0
    db.close()


# ----------------------------------------------------------------------------- synthetic world


def test_world_is_deterministic() -> None:
    a = World(seed=3, n_games=50, anchor=START)
    b = World(seed=3, n_games=50, anchor=START)
    c = World(seed=4, n_games=50, anchor=START)
    t = START + 5 * HOUR
    assert [a.players(g, t) for g in a.games] == [b.players(g, t) for g in b.games]
    assert [g.name for g in a.games] != [g.name for g in c.games]


def test_world_has_every_pattern_and_ground_truth() -> None:
    w = World(seed=42, n_games=600, anchor=START)
    patterns = {g.pattern for g in w.games}
    assert patterns == set(PATTERNS)
    assert len(w.truth_rows) == 600


def test_world_gap_rate_is_roughly_as_configured() -> None:
    w = World(seed=1, n_games=40, anchor=START, gap_rate=0.05)
    hours = [(g, START + h * HOUR) for g in w.games for h in range(24 * 7)]
    rate = sum(w.is_missing(g, t) for g, t in hours) / len(hours)
    assert 0.03 < rate < 0.07


def test_breakouts_grow_and_declines_shrink() -> None:
    w = World(seed=42, n_games=600, anchor=START)

    def ratio(pattern: str) -> float:
        gs = [g for g in w.games if g.pattern == pattern]
        later = sum(w.level(g, START + 25 * DAY) for g in gs)
        earlier = sum(w.level(g, START - 25 * DAY) for g in gs)
        return later / earlier

    assert ratio("breakout") > 1.5
    assert ratio("decline") < 0.9


def test_seed_demo_writes_a_demo_database(settings: Settings, tmp_path: Path) -> None:
    summary = seed_demo(settings, seed=5, n_games=40, days=1, anchor=START, path=tmp_path / "s.db")
    assert summary.runs > 0 and summary.requests > 0
    assert summary.max_requests_per_day <= settings.provider("synthetic").ceiling
    conn = sqlite3.connect(summary.path)
    assert conn.execute("SELECT value FROM db_meta WHERE key = 'mode'").fetchone()[0] == "demo"
    assert conn.execute("SELECT COUNT(*) FROM synthetic_truth").fetchone()[0] == 40
    conn.close()
