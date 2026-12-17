"""Shared test fixtures.

Every test runs against throwaway SQLite files in pytest's ``tmp_path``, a simulated clock and
the in-process fake vendor. No test touches the network, the real data folder or any credential.
"""

from __future__ import annotations

import dataclasses
import os
import random
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from marketintel.config import Settings, load_settings
from marketintel.db.mode import open_database
from marketintel.demo.world import World
from marketintel.timeutil import SimClock, parse_iso
from marketintel.wiring import Collector, build_collector

START = parse_iso("2026-11-02T00:00:00Z") or 0  # a Monday

# No test may ever go live, whatever the settings file says, so the
# kill-switch is set for the whole test process, before any fixture reads the settings. A test
# that needs the gate open builds its own settings and always passes a fake transport.
os.environ["MI_LIVE_COLLECTION"] = "0"


@pytest.fixture(autouse=True)
def _no_real_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Make sure no test can pick up a real key or the real data folder."""
    monkeypatch.delenv("MI_CCUCHECK_API_KEY", raising=False)
    # The evaluation harness (evals/) uses an Anthropic key; no test may ever see a real one.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("MI_LIVE_COLLECTION", "0")  # see the note at the top of this file
    monkeypatch.setenv("MI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MI_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.delenv("MI_CONFIG", raising=False)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = load_settings(load_env_file=False)
    return dataclasses.replace(base, data_dir=tmp_path / "data", backup_dir=tmp_path / "backups")


@pytest.fixture
def clock() -> SimClock:
    return SimClock(START)


@pytest.fixture
def world() -> World:
    return World(seed=7, n_games=60, anchor=START)


@pytest.fixture
def demo_conn(tmp_path: Path, clock: SimClock) -> Iterator[sqlite3.Connection]:
    conn = open_database(tmp_path / "demo.db", "demo", clock.now())
    yield conn
    conn.close()


@pytest.fixture
def collector(
    settings: Settings, clock: SimClock, world: World, demo_conn: sqlite3.Connection
) -> Iterator[Collector]:
    c = build_collector(
        settings, clock, "synthetic", conn=demo_conn, world=world, rng=random.Random(0)
    )
    yield c
    c.close()


@dataclasses.dataclass(frozen=True)
class Seeded:
    """A demo database built once per test session (it takes a while) and shared read-mostly."""

    settings: Settings
    now: int  # the end of the simulated recording


@pytest.fixture(scope="session")
def seeded(tmp_path_factory: pytest.TempPathFactory) -> Seeded:
    """Twelve simulated days of collection over 120 synthetic games, starting on a Monday."""
    from marketintel.analysis.engine import data_now
    from marketintel.demo.seed import seed_demo

    root = tmp_path_factory.mktemp("seeded")
    base = load_settings(load_env_file=False)
    # hot_max=60 so the database holds all three kinds of game: hourly, daily-only and unfollowed.
    settings = dataclasses.replace(
        base, data_dir=root / "data", backup_dir=root / "backups", hot_max=60, warm_max=45
    )
    seed_demo(settings, seed=7, n_games=120, days=12, anchor=START)
    conn = open_database(settings.db_path("demo"), "demo", START)
    try:
        return Seeded(settings, data_now(conn, "synthetic", 0))
    finally:
        conn.close()


@pytest.fixture
def seeded_conn(seeded: Seeded) -> Iterator[sqlite3.Connection]:
    conn = open_database(seeded.settings.db_path("demo"), "demo", seeded.now)
    yield conn
    conn.close()


@pytest.fixture
def seeded_copy(seeded: Seeded, tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A private copy of the seeded database, for tests that write tags, notes or predictions."""
    source = sqlite3.connect(seeded.settings.db_path("demo"))
    target = sqlite3.connect(tmp_path / "copy.db")
    source.backup(target)
    source.close()
    target.close()
    conn = open_database(tmp_path / "copy.db", "demo", seeded.now)
    yield conn
    conn.close()
