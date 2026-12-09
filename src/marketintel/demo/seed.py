"""``mi demo seed``: build a demo database by *simulating* days of real collection.

How it works
------------
1. Create a fresh ``demo.db`` (mode ``demo``) and store the world's settings (seed, size, anchor)
   in ``db_meta``, plus each fictional game's planted pattern in ``synthetic_truth``.
2. Start a :class:`~marketintel.timeutil.SimClock` at the anchor and, every simulated 15
   minutes, run the real collector exactly as Task Scheduler would.
3. The collector talks to the fake vendor through the real HTTP client, so the demo data passes
   through the same budget, retries, versioning and coverage logic as live data would.

Nothing here reads the network, the vault, or any credential.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from marketintel.collect.runner import run_collection
from marketintel.config import Settings
from marketintel.db.connection import transaction
from marketintel.db.mode import open_database
from marketintel.demo.world import World
from marketintel.timeutil import DAY, HOUR, MINUTE, SimClock, SystemClock, day_start
from marketintel.wiring import build_collector


@dataclass(frozen=True)
class SeedSummary:
    path: Path
    games_in_world: int
    simulated_days: int
    runs: int
    requests: int
    max_requests_per_day: int


def seed_demo(
    settings: Settings,
    *,
    seed: int = 42,
    n_games: int = 600,
    days: int = 3,
    anchor: int | None = None,
    path: Path | None = None,
    force: bool = False,
    step_minutes: int = 15,
    progress: Callable[[str], None] | None = None,
) -> SeedSummary:
    path = path or settings.db_path("demo")
    if path.exists():
        if not force:
            raise FileExistsError(f"{path} exists; pass --force to rebuild the demo database")
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)

    if anchor is None:  # end the simulation at the current hour, so the demo looks "live"
        now = SystemClock().now()
        anchor = now - now % HOUR - days * DAY
    clock = SimClock(anchor)
    world = World(seed=seed, n_games=n_games, anchor=anchor)
    conn = open_database(path, "demo", clock.now())
    with transaction(conn):
        conn.execute(
            "INSERT INTO db_meta (key, value) VALUES ('synthetic_world', ?)",
            (json.dumps({"seed": seed, "n_games": n_games, "anchor": anchor}),),
        )
        conn.executemany(
            "INSERT INTO synthetic_truth (place_id, name, pattern, params) VALUES (?, ?, ?, ?)",
            [
                (pid, name, pattern, json.dumps(params, sort_keys=True))
                for pid, name, pattern, params in world.truth_rows
            ],
        )

    collector = build_collector(settings, clock, "synthetic", conn=conn, world=world)
    runs = requests = 0
    per_day: dict[int, int] = {}
    end = anchor + days * DAY
    try:
        while clock.now() < end:
            report = run_collection(
                conn,
                collector.ctx,
                collector.budget,
                requests_counter=lambda: collector.client.requests_sent,
            )
            if report.outcomes:
                runs += 1
                requests += report.requests
                d = day_start(clock.now())
                per_day[d] = per_day.get(d, 0) + report.requests
                if progress:
                    jobs = ", ".join(f"{o.job}:{o.status}" for o in report.outcomes)
                    progress(f"{clock.now() - anchor:>8}s  {report.requests:>4} req  {jobs}")
            clock.advance(step_minutes * MINUTE)
    finally:
        collector.close()
        conn.close()
    return SeedSummary(
        path=path,
        games_in_world=n_games,
        simulated_days=days,
        runs=runs,
        requests=requests,
        max_requests_per_day=max(per_day.values(), default=0),
    )
