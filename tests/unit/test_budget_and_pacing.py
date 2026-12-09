"""Budget reservations (atomic, crash-safe, prioritised) and per-minute pacing."""

from __future__ import annotations

import dataclasses
import sqlite3
import threading
from collections import deque
from pathlib import Path

import pytest

from marketintel.config import Settings
from marketintel.db.connection import connect, transaction
from marketintel.db.mode import open_database
from marketintel.http.budget import RESERVATION_LEASE_SECONDS, BudgetGuard
from marketintel.http.ratelimit import TokenBucket
from marketintel.sources.base import BudgetExhaustedError
from marketintel.timeutil import SimClock


def _guard(
    conn: sqlite3.Connection, settings: Settings, clock: SimClock, ceiling: int = 100
) -> BudgetGuard:
    provider = dataclasses.replace(settings.provider("synthetic"), ceiling=ceiling)
    return BudgetGuard(conn, provider, settings.priority_fractions, clock)


def test_reserve_and_settle_counts_usage(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock)
    a = g.reserve("history")
    b = g.reserve("lists")
    assert g.usage().reserved == 2
    g.settle(a, sent=True)
    g.settle(b, sent=False)
    u = g.usage()
    assert (u.used, u.reserved, u.released, u.effective_used) == (1, 0, 1, 1)


def test_ceiling_is_never_exceeded(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock, ceiling=10)
    for _ in range(10):
        g.settle(g.reserve("history"), sent=True)
    with pytest.raises(BudgetExhaustedError):
        g.reserve("history")
    assert g.usage().effective_used == 10


def test_low_priority_jobs_stop_first(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock, ceiling=100)  # search fraction 0.6 -> stops at 60
    for _ in range(60):
        g.settle(g.reserve("search"), sent=True)
    with pytest.raises(BudgetExhaustedError, match="search"):
        g.reserve("search")
    g.settle(g.reserve("history"), sent=True)  # history still has headroom
    assert g.limit_for("search") == 60
    assert g.limit_for("history") == 100


def test_crash_between_reserve_and_settle_over_counts_safely(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock)
    g.reserve("history")  # the process "dies" here: never settled
    assert g.usage().effective_used == 1  # still counted
    clock.advance(RESERVATION_LEASE_SECONDS + 1)
    assert g.sweep_orphans() == 1
    u = g.usage()
    assert (u.used, u.reserved) == (1, 0)


def test_provider_reported_usage_wins_when_higher(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock, ceiling=100)
    g.settle(g.reserve("history"), sent=True)
    g.observe(quota_limit=1000, remaining=910, reset_in_s=3600)  # provider: 90 used
    u = g.usage()
    assert (u.effective_used, u.drift) == (90, 89)
    for _ in range(10):
        g.settle(g.reserve("history"), sent=True)
    g.observe(quota_limit=1000, remaining=900, reset_in_s=3600)
    with pytest.raises(BudgetExhaustedError):
        g.reserve("history")


def test_reservation_refuses_to_join_another_transaction(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock)
    with transaction(demo_conn), pytest.raises(RuntimeError, match="another transaction"):
        g.reserve("history")


def test_budget_resets_on_a_new_utc_day(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    g = _guard(demo_conn, settings, clock, ceiling=3)
    for _ in range(3):
        g.settle(g.reserve("history"), sent=True)
    with pytest.raises(BudgetExhaustedError):
        g.reserve("history")
    clock.advance(86_400)
    g.reserve("history")


def test_concurrent_connections_never_overspend(
    tmp_path: Path, settings: Settings, clock: SimClock
) -> None:
    """8 threads, each with its own connection (as separate processes would have), race for 150."""
    path = tmp_path / "race.db"
    open_database(path, "demo", clock.now()).close()
    granted: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        conn = connect(path)
        g = _guard(conn, settings, clock, ceiling=150)
        mine = 0
        for _ in range(60):
            try:
                g.reserve("history")
                mine += 1
            except BudgetExhaustedError:
                pass
        with lock:
            granted.append(mine)
        conn.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(granted) == 150  # exactly the ceiling: no double-spending, no lost slots
    conn = connect(path)
    assert _guard(conn, settings, clock, ceiling=150).usage().effective_used == 150
    conn.close()


# ----------------------------------------------------------------------------- pacing


@pytest.mark.parametrize("per_minute", [60, 600, 7])
def test_token_bucket_never_exceeds_limit_in_any_sliding_minute(per_minute: int) -> None:
    clock = SimClock(1_000_000)
    bucket = TokenBucket(per_minute, clock)
    window: deque[int] = deque()
    worst = 0
    for _ in range(per_minute * 5):
        bucket.acquire()
        now = clock.now()
        window.append(now)
        while window[0] <= now - 60:
            window.popleft()
        worst = max(worst, len(window))
    assert worst <= per_minute


def test_token_bucket_rejects_nonsense() -> None:
    with pytest.raises(ValueError, match="positive"):
        TokenBucket(0, SimClock(0))
