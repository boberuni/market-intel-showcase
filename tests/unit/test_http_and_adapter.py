"""The HTTP client's failure handling and the CCUCheck adapter's parsing.

The fake vendor injects each failure on demand. That proves the retry, error and logging rules
in ``http/client.py`` without a real server.
"""

from __future__ import annotations

import json
import random
import sqlite3

import httpx
import pytest

from marketintel.config import Settings
from marketintel.demo.world import World
from marketintel.http.budget import BudgetGuard
from marketintel.http.client import ApiClient
from marketintel.http.ratelimit import TokenBucket
from marketintel.sources.base import (
    BadResponseError,
    GameRef,
    NotFoundError,
    RateLimitedError,
    TransientError,
    UnauthorizedError,
)
from marketintel.sources.ccucheck import CCUCheckSource
from marketintel.timeutil import DAY, SimClock
from marketintel.wiring import Collector


def _fetches(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM fetch_log ORDER BY id").fetchall()


def _visible_game(collector: Collector, world: World, clock: SimClock) -> GameRef:
    g = next(g for g in world.games if not world.hidden(g, clock.now()))
    return GameRef(place_id=g.place_id)


def test_success_is_logged_and_budgeted(collector: Collector) -> None:
    snaps = collector.source.charts(limit=10)
    assert {s.list_kind for s in snaps} == {
        "chart:top-playing-now",
        "chart:top-trending",
        "chart:up-and-coming",
    }
    rows = _fetches(collector.conn)
    assert len(rows) == 1
    assert (rows[0]["endpoint"], rows[0]["http_status"], rows[0]["ok"]) == ("/charts", 200, 1)
    assert rows[0]["ratelimit_remaining"] == 999
    assert collector.budget.usage().used == 1


@pytest.mark.parametrize("fault", ["500", "503", "timeout", "malformed"])
def test_transient_failures_are_retried(collector: Collector, fault: str) -> None:
    assert collector.vendor is not None
    collector.vendor.inject("/charts", fault, times=2)
    collector.source.charts(limit=5)  # succeeds on the 3rd attempt
    rows = _fetches(collector.conn)
    assert [r["ok"] for r in rows] == [0, 0, 1]
    assert collector.budget.usage().used == 3  # every attempt costs budget


def test_persistent_failure_gives_up(collector: Collector) -> None:
    assert collector.vendor is not None
    collector.vendor.inject("/charts", "503", times=10)
    with pytest.raises(TransientError, match="gave up after 4 attempts"):
        collector.source.charts(limit=5)
    collector.vendor.inject("/top", "malformed", times=10)
    with pytest.raises(BadResponseError, match="malformed JSON"):
        collector.source.top(offset=0, limit=5)


def test_429_with_retry_after_waits_then_succeeds(collector: Collector, clock: SimClock) -> None:
    assert collector.vendor is not None
    collector.vendor.inject("/charts", "429")
    slept_before = clock.slept
    collector.source.charts(limit=5)
    assert clock.slept - slept_before >= 7  # honoured Retry-After: 7
    assert [r["http_status"] for r in _fetches(collector.conn)] == [429, 200]


def test_daily_429_stops_without_retrying(collector: Collector) -> None:
    assert collector.vendor is not None
    collector.vendor.inject("/charts", "429-day")
    with pytest.raises(RateLimitedError):
        collector.source.charts(limit=5)
    assert len(_fetches(collector.conn)) == 1


def test_401_is_fatal_and_not_retried(collector: Collector) -> None:
    assert collector.vendor is not None
    collector.vendor.inject("/charts", "401", times=5)
    with pytest.raises(UnauthorizedError):
        collector.source.charts(limit=5)
    assert len(_fetches(collector.conn)) == 1


def test_hidden_recent_game_is_not_found(
    collector: Collector, world: World, clock: SimClock
) -> None:
    hidden = next(
        g for g in world.games if world.hidden(g, clock.now()) and g.created_at < clock.now()
    )
    with pytest.raises(NotFoundError):
        collector.source.game(GameRef(place_id=hidden.place_id))
    with pytest.raises(NotFoundError):
        collector.source.game(GameRef(place_id=123))


def test_history_beyond_plan_is_a_bad_request_not_an_auth_error(
    collector: Collector, world: World, clock: SimClock
) -> None:
    ref = _visible_game(collector, world, clock)
    with pytest.raises(BadResponseError, match="max_days=30"):
        collector.source.history(ref, days=31, resolution="hour")


def test_api_key_is_sent_in_header_and_never_logged(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    secret = "cck_test_key_do_not_log"
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(500, json={"error": {"code": "internal", "message": secret}})
        return httpx.Response(200, json={"data": [], "link": None, "as_of": None})

    provider = settings.provider("synthetic")
    budget = BudgetGuard(demo_conn, provider, settings.priority_fractions, clock)
    client = ApiClient(
        source="synthetic",
        base_url=provider.base_url,
        user_agent="ua-test",
        conn=demo_conn,
        budget=budget,
        limiter=TokenBucket(60, clock),
        clock=clock,
        api_key=secret,
        transport=httpx.MockTransport(handler),
        rng=random.Random(1),
    )
    CCUCheckSource(client, name="synthetic").top(offset=0, limit=5)
    assert seen[0].headers["Authorization"] == f"Bearer {secret}"
    assert seen[0].headers["User-Agent"] == "ua-test"
    assert secret not in str(seen[0].url)
    dump = json.dumps([dict(r) for r in _fetches(demo_conn)])
    assert secret not in dump
    assert "***" in dump  # the error message that echoed the key was redacted


# ----------------------------------------------------------------------------- adapter parsing


def test_charts_keep_hidden_entries_without_a_game(
    collector: Collector, world: World, clock: SimClock
) -> None:
    snaps = {s.list_kind: s for s in collector.source.charts(limit=100)}
    entries = snaps["chart:top-playing-now"].entries
    assert [e.position for e in entries] == list(range(1, len(entries) + 1))
    hidden = [e for e in entries if e.game is None]
    assert hidden, "the small world should contain games hidden as 'recent'"
    assert all(e.extra.get("hidden") == "recent" for e in hidden)
    assert all(isinstance(e.game.place_id, int) for e in entries if e.game is not None)


def test_history_omits_missing_buckets_instead_of_zeroing(
    collector: Collector, world: World, clock: SimClock
) -> None:
    ref = _visible_game(collector, world, clock)
    g = world.by_place[ref.place_id or 0]
    series = collector.source.history(ref, days=10, resolution="hour")
    got = {p.bucket_start for p in series.points}
    start = clock.now() - 10 * DAY
    expected_missing = {t for t in range(start, clock.now(), 3600) if world.is_missing(g, t)}
    assert expected_missing, "seed should produce some missing hours"
    assert not (got & expected_missing)
    assert series.vendor_gaps == len(expected_missing)
    assert all(p.players_avg is not None for p in series.points)


def test_game_details_convert_ids_and_dates(
    collector: Collector, world: World, clock: SimClock
) -> None:
    ref = _visible_game(collector, world, clock)
    d = collector.source.game(ref)
    g = world.by_place[ref.place_id or 0]
    assert (d.ref.place_id, d.ref.universe_id) == (g.place_id, g.universe_id)
    assert d.created_on_roblox == g.created_at
    assert d.creator_name == g.creator_name


@pytest.mark.parametrize(
    "payload",
    [[], {"no": "data"}, {"data": {"not": "a list"}}, {"data": [{"key": "x", "entries": "nope"}]}],
)
def test_wrong_shapes_raise_bad_response(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock, payload: object
) -> None:
    provider = settings.provider("synthetic")
    client = ApiClient(
        source="synthetic",
        base_url=provider.base_url,
        user_agent="t",
        conn=demo_conn,
        budget=BudgetGuard(demo_conn, provider, settings.priority_fractions, clock),
        limiter=TokenBucket(60, clock),
        clock=clock,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload)),
    )
    with pytest.raises(BadResponseError):
        CCUCheckSource(client, name="synthetic").charts(limit=5)


def _adapter(
    conn: sqlite3.Connection, settings: Settings, clock: SimClock, payload: object
) -> CCUCheckSource:
    provider = settings.provider("synthetic")
    client = ApiClient(
        source="synthetic",
        base_url=provider.base_url,
        user_agent="t",
        conn=conn,
        budget=BudgetGuard(conn, provider, settings.priority_fractions, clock),
        limiter=TokenBucket(60, clock),
        clock=clock,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload)),
    )
    return CCUCheckSource(client, name="synthetic")


REF = GameRef(place_id=1)

BAD_PAYLOADS = [
    ("charts", {"data": [{"key": "x", "entries": ["not an object"]}]}),
    ("top", {"data": ["not an object"]}),
    ("game", {"data": {"name": "no ids"}}),
    ("history", {"data": {"points": "nope"}}),
    ("history", {"data": {"points": [42]}}),
    ("compare", {"data": {"games": "nope"}}),
    ("compare", {"data": {"games": [{"place_id": "1", "daily": "nope"}]}}),
    ("compare", {"data": {"games": [{"place_id": "1", "daily": [7]}]}}),
    ("changes", {"data": {"changes": "nope"}}),
]


@pytest.mark.parametrize(("method", "payload"), BAD_PAYLOADS)
def test_each_endpoint_rejects_a_wrong_shape(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock, method: str, payload: object
) -> None:
    src = _adapter(demo_conn, settings, clock, payload)
    calls = {
        "charts": lambda: src.charts(limit=5),
        "top": lambda: src.top(offset=0, limit=5),
        "game": lambda: src.game(REF),
        "history": lambda: src.history(REF, days=2, resolution="hour"),
        "compare": lambda: src.compare([REF, GameRef(place_id=2)], days=2),
        "changes": lambda: src.changes(REF),
    }
    with pytest.raises(BadResponseError):
        calls[method]()


def test_unusable_values_become_missing_not_zero(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    """Junk in a field must turn into None ("unknown"), never into 0 or a guess."""
    payload = {
        "data": {
            "points": [
                {"t": "2026-11-01T00:00:00Z", "players": "12.5", "peak": "abc", "low": True},
                {"t": None, "players": 5},  # no time: skipped
                {"t": "2026-11-01T01:00:00Z", "players": None, "peak": 9},  # null stays null
            ]
        }
    }
    series = _adapter(demo_conn, settings, clock, payload).history(REF, days=2, resolution="hour")
    assert len(series.points) == 2
    first, second = series.points
    assert (first.players_avg, first.players_peak, first.players_low) == (12.5, None, None)
    assert (second.players_avg, second.players_peak) == (None, 9)
    assert series.vendor_gaps is None


def test_change_times_accept_seconds_milliseconds_and_iso(
    demo_conn: sqlite3.Connection, settings: Settings, clock: SimClock
) -> None:
    payload = {
        "data": {
            "changes": [
                {"id": "a", "kind": "update", "at": 1_800_000_000},
                {"id": "b", "kind": "icon", "at": 1_800_000_000_000},
                {"id": "c", "kind": "title", "at": "2027-01-15T08:00:00Z"},
                {"id": "d", "kind": "update", "at": None},  # unusable: dropped
                "junk",
            ]
        }
    }
    events = _adapter(demo_conn, settings, clock, payload).changes(REF)
    assert [e.kind for e in events] == ["update", "icon", "title"]
    assert events[0].observed_at == events[1].observed_at == 1_800_000_000
    assert events[2].observed_at == 1_800_000_000
