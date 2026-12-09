"""Wiring: builds the objects a command needs (database, budget, HTTP client, source).

How it works
------------
This is the one place that knows how the pieces fit together (a "composition root"). Everything
else receives its collaborators as arguments, which is what makes the rest testable: tests build
the same objects with a simulated clock and a fake transport.

It also enforces the **live-collection gate**. A real provider is only built when *all* of these
hold:

1. ``live_collection_enabled = true`` in settings;
2. the provider's written permission is recorded (``[permissions.<name>]``);
3. an API key is present (from the environment, never the settings file);
4. the database is a ``live`` database (checked again by ``db/mode.py`` before any write).

The synthetic source needs none of that, because it never leaves the process.
"""

from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass

import httpx

from marketintel.collect.jobs import JobContext
from marketintel.config import Settings
from marketintel.db.mode import Mode, open_database
from marketintel.demo.fake_vendor import FakeVendor
from marketintel.demo.world import World
from marketintel.http.budget import BudgetGuard
from marketintel.http.client import ApiClient
from marketintel.http.ratelimit import TokenBucket
from marketintel.sources.base import DataSource
from marketintel.sources.ccucheck import CCUCheckSource
from marketintel.timeutil import Clock


class LiveCollectionRefusedError(RuntimeError):
    """Live collection isn't allowed yet. The message says which condition is missing."""


@dataclass
class Collector:
    conn: sqlite3.Connection
    client: ApiClient
    source: DataSource
    budget: BudgetGuard
    ctx: JobContext
    vendor: FakeVendor | None = None  # only for the synthetic source

    def close(self) -> None:
        self.client.close()


def mode_for_source(source: str) -> Mode:
    return "demo" if source == "synthetic" else "live"


def check_live_allowed(settings: Settings, provider: str) -> None:
    problems = []
    if not settings.live_collection_enabled:
        problems.append("live_collection_enabled is false in config/settings.toml")
    perm = settings.permissions.get(provider)
    if perm is None or not perm.granted:
        problems.append(
            f"no recorded written permission for {provider!r} ([permissions.*] in settings)"
        )
    if provider == "ccucheck" and not settings.ccucheck_api_key:
        problems.append("MI_CCUCHECK_API_KEY is not set (.env)")
    if provider != "ccucheck":
        problems.append(f"no adapter for provider {provider!r} yet")
    if problems:
        raise LiveCollectionRefusedError("live collection refused:\n  - " + "\n  - ".join(problems))


def world_from_meta(conn: sqlite3.Connection) -> World:
    row = conn.execute("SELECT value FROM db_meta WHERE key = 'synthetic_world'").fetchone()
    if row is None:
        raise RuntimeError("this demo database has no synthetic world; run `mi demo seed` first")
    cfg = json.loads(str(row[0]))
    return World(seed=int(cfg["seed"]), n_games=int(cfg["n_games"]), anchor=int(cfg["anchor"]))


def build_collector(
    settings: Settings,
    clock: Clock,
    source: str,
    *,
    conn: sqlite3.Connection | None = None,
    world: World | None = None,
    transport: httpx.BaseTransport | None = None,
    rng: random.Random | None = None,
) -> Collector:
    """Build everything needed to collect from ``source`` (synthetic or ccucheck)."""
    provider = settings.provider(source)
    if source != "synthetic":
        check_live_allowed(settings, source)
    if conn is None:
        conn = open_database(
            settings.db_path(mode_for_source(source)), mode_for_source(source), clock.now()
        )
    vendor = None
    api_key = None
    if source == "synthetic":
        world = world or world_from_meta(conn)
        vendor = FakeVendor(
            world,
            clock,
            daily_limit=provider.daily_limit,
            per_minute=provider.per_minute,
            history_days=provider.history_window_days,
        )
        transport = transport or vendor.transport()
    elif source == "ccucheck":
        api_key = settings.ccucheck_api_key
    budget = BudgetGuard(conn, provider, settings.priority_fractions, clock)
    client = ApiClient(
        source=source,
        base_url=provider.base_url,
        user_agent=settings.user_agent,
        conn=conn,
        budget=budget,
        limiter=TokenBucket(provider.per_minute, clock),
        clock=clock,
        api_key=api_key,
        transport=transport,
        rng=rng,
    )
    adapter: DataSource = CCUCheckSource(client, name=source)
    ctx = JobContext(conn=conn, source=adapter, settings=settings, provider=provider, clock=clock)
    return Collector(
        conn=conn, client=client, source=adapter, budget=budget, ctx=ctx, vendor=vendor
    )
