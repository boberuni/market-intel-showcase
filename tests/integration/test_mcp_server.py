"""The read-only MCP server: its values, its filters, its bounds and its safety.

Every call goes through a real MCP client connected in-process (``Client(server)``), so the
tests see exactly what a model would see: the JSON text of each result and its ``is_error``
flag. The database is the tiny made-up one from ``tests/mcp_fixture.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from marketintel.mcp import __main__ as mcp_main
from marketintel.mcp import queries
from marketintel.mcp.descriptions import DESCRIPTIONS, V1, V2
from marketintel.mcp.server import build_server, open_readonly, run_query

from ..mcp_fixture import (
    ALPHA,
    BETA,
    GAMMA,
    NOW,
    SECRET_CREATOR,
    STALE,
    T0,
    VENDOR_ONLY,
    build_fixture_db,
)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return build_fixture_db(tmp_path / "fixture.db")


async def _call_many(db: Path, calls: list[tuple[str, dict[str, Any]]]) -> list[tuple[bool, str]]:
    async with Client(build_server(db, "v2")) as client:
        out = []
        for name, args in calls:
            result = await client.call_tool(name, args)
            text = result.content[0].text if result.content else ""  # type: ignore[union-attr]
            out.append((bool(result.is_error), text))
        return out


def call(db: Path, name: str, **args: Any) -> dict[str, Any]:
    """One successful tool call, parsed from the JSON text the model would read."""
    [(is_error, text)] = asyncio.run(_call_many(db, [(name, args)]))
    assert not is_error, text
    parsed: dict[str, Any] = json.loads(text)
    return parsed


def call_error(db: Path, name: str, **args: Any) -> str:
    [(is_error, text)] = asyncio.run(_call_many(db, [(name, args)]))
    assert is_error, text
    return text


# --- values -------------------------------------------------------------------------------------


def test_search_by_newest_name_and_by_any_id(db: Path) -> None:
    found = call(db, "search_games", query="alpha")
    assert [g["game_id"] for g in found["games"]] == [ALPHA]
    alpha = found["games"][0]
    assert alpha["name"] == "[UPD] Alpha Tycoon"  # the newest Roblox name, not the vendor's
    assert alpha["current_players"] == 240
    assert found["data_as_of"] == "2026-12-10T12:00:00Z"  # newest Roblox sample, not the vendor's
    # An old name no longer matches; universe and place ids do.
    assert call(db, "search_games", query="Old Alpha")["games"] == []
    assert call(db, "search_games", query="1001")["games"][0]["game_id"] == ALPHA
    assert call(db, "search_games", query="2002")["games"][0]["game_id"] == BETA
    assert call(db, "search_games", query=" 3 ")["games"][0]["game_id"] == GAMMA


def test_search_escapes_like_wildcards_and_orders_by_players(db: Path) -> None:
    assert [g["game_id"] for g in call(db, "search_games", query="%")["games"]] == [STALE]
    assert [g["game_id"] for g in call(db, "search_games", query="_")["games"]] == [STALE]
    everything = call(db, "search_games", query="a", limit=2)
    assert everything["matches"] == 3 and len(everything["games"]) == 2
    assert [g["game_id"] for g in everything["games"]] == [BETA, ALPHA]
    # Odd "numbers" are just text: no crash, no match.
    assert call(db, "search_games", query="9" * 40)["games"] == []
    assert call(db, "search_games", query="²")["games"] == []


def test_game_history_summary_and_daily_rows(db: Path) -> None:
    h = call(db, "game_history", game_id=ALPHA, days=60)
    assert h["samples"] == 15
    assert h["first_sample_at"] == "2026-12-07T00:00:00Z"
    assert (h["peak_players"], h["peak_at"]) == (900, "2026-12-08T06:00:00Z")
    assert h["visits"] == 1000 + 100 * 14
    assert h["current_players"] == 240
    days = {d["date"]: d for d in h["daily"]}
    assert list(days) == ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]
    assert days["2026-12-07"]["avg_players"] == 115.0  # (100 + 110 + 120 + 130) / 4
    assert days["2026-12-08"]["peak_players"] == 900
    assert days["2026-12-10"]["samples"] == 3 and days["2026-12-10"]["partial_day"] is True
    assert days["2026-12-09"]["partial_day"] is False
    # `days` limits the daily rows, counted in UTC days back from the newest sample.
    assert [d["date"] for d in call(db, "game_history", game_id=ALPHA, days=2)["daily"]] == [
        "2026-12-09",
        "2026-12-10",
    ]


def test_stale_game_has_unknown_current_players_not_zero(db: Path) -> None:
    h = call(db, "game_history", game_id=STALE)
    assert h["current_players"] is None and h["current_at"] is None
    assert h["last_sample_at"] == "2026-12-10T10:00:00Z"


def test_top_games_current_peak_average(db: Path) -> None:
    current = call(db, "top_games")
    assert [(g["game_id"], g["current_players"]) for g in current["games"]] == [
        (BETA, 360),
        (ALPHA, 240),
        (GAMMA, 50),
    ]  # the stale game is left out, not ranked as 0
    peak = call(db, "top_games", metric="peak", limit=1)
    assert [(g["game_id"], g["peak_players"]) for g in peak["games"]] == [(ALPHA, 900)]
    # A one-day window starts 24 h before the newest sample: samples i = 10..14.
    avg = call(db, "top_games", metric="average", days=1)
    by_id = {g["game_id"]: g for g in avg["games"]}
    assert by_id[ALPHA]["avg_players"] == 220.0 and by_id[ALPHA]["samples"] == 5
    assert avg["window"] == "last 1 days"


def test_top_games_genre_matches_sub_genres_only_at_the_separator(db: Path) -> None:
    ids = lambda **kw: [g["game_id"] for g in call(db, "top_games", **kw)["games"]]  # noqa: E731
    assert ids(genre="Strategy") == [BETA, GAMMA]
    assert ids(genre="strategy > tower defense") == [BETA]
    assert ids(genre="Strat") == []
    assert ids(genre="Simulation", metric="peak") == [ALPHA]


def test_compare_games_side_by_side(db: Path) -> None:
    c = call(db, "compare_games", game_ids=[ALPHA, BETA, ALPHA])  # duplicates are dropped
    a, b = c["games"]
    assert (a["game_id"], b["game_id"]) == (ALPHA, BETA)
    assert (a["peak_players"], b["peak_players"]) == (900, 500)
    assert a["visits_gained"] == 2400 - 1200 and b["visits_gained"] is None
    assert b["visits"] is None  # never recorded: unknown, not 0
    windowed = call(db, "compare_games", game_ids=[ALPHA, GAMMA], days=1)
    assert windowed["games"][0]["samples"] == 5
    assert windowed["games"][0]["first_sample_in_window"] == "2026-12-09T12:00:00Z"


# --- what never comes out -----------------------------------------------------------------------


def test_vendor_rows_and_vendor_only_games_are_invisible(db: Path) -> None:
    assert call(db, "search_games", query="Vendor")["games"] == []
    assert call(db, "search_games", query=str(VENDOR_ONLY))["games"] == []
    assert "no game" in call_error(db, "game_history", game_id=VENDOR_ONLY)
    assert "no game" in call_error(db, "compare_games", game_ids=[ALPHA, VENDOR_ONLY])
    peaks = call(db, "top_games", metric="peak", limit=25)
    assert max(g["peak_players"] for g in peaks["games"]) == 900  # not the vendor's 99,999


def test_no_creator_fields_in_any_answer(db: Path) -> None:
    results = asyncio.run(
        _call_many(
            db,
            [
                ("search_games", {"query": "a"}),
                ("game_history", {"game_id": ALPHA}),
                ("top_games", {"metric": "peak"}),
                ("compare_games", {"game_ids": [ALPHA, BETA]}),
            ],
        )
    )
    for is_error, text in results:
        assert not is_error
        assert SECRET_CREATOR not in text and "creator" not in text.lower()


# --- bounds -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("search_games", {"query": ""}),
        ("search_games", {"query": "   "}),
        ("search_games", {"query": "x" * 101}),
        ("search_games", {"query": "a", "limit": 26}),
        ("game_history", {"game_id": 0}),
        ("game_history", {"game_id": 2**63}),
        ("game_history", {"game_id": ALPHA, "days": 61}),
        ("game_history", {"game_id": 999}),
        ("top_games", {"metric": "median"}),
        ("top_games", {"days": 0}),
        ("top_games", {"limit": 0}),
        ("top_games", {"genre": "x" * 61}),
        ("compare_games", {"game_ids": [ALPHA]}),
        ("compare_games", {"game_ids": [ALPHA, ALPHA]}),
        ("compare_games", {"game_ids": [1, 2, 3, 4, 5, 6]}),
        ("compare_games", {"game_ids": [ALPHA, BETA], "days": 61}),
    ],
)
def test_bad_values_come_back_as_error_results(db: Path, name: str, args: dict[str, Any]) -> None:
    call_error(db, name, **args)


def test_query_functions_cap_values_when_called_directly(db: Path) -> None:
    conn = open_readonly(db)
    try:
        assert len(queries.top_games(conn, "peak", days=10_000, limit=10_000)["games"]) == 4
        with pytest.raises(ValueError, match="metric"):
            queries.top_games(conn, "median")
    finally:
        conn.close()


# --- read-only, lock handling ------------------------------------------------------------------


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_connection_refuses_writes_and_calls_leave_the_file_unchanged(db: Path) -> None:
    before = _sha(db)
    conn = open_readonly(db)
    try:
        with pytest.raises(sqlite3.OperationalError, match=r"readonly|read-only|query_only"):
            conn.execute("INSERT INTO db_meta (key, value) VALUES ('x', 'y')")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM player_samples")
    finally:
        conn.close()
    call(db, "search_games", query="a")
    call(db, "game_history", game_id=ALPHA)
    call(db, "top_games", metric="average", genre="Strategy")
    call(db, "compare_games", game_ids=[ALPHA, BETA, GAMMA])
    assert _sha(db) == before


def test_missing_database_is_an_error_not_a_new_file(tmp_path: Path) -> None:
    missing = tmp_path / "nope.db"
    text = call_error(missing, "top_games")
    assert "not found" in text
    assert not missing.exists()


def _rollback_journal_copy(db: Path) -> Path:
    """The fixture in rollback-journal mode, where a writer's exclusive lock blocks readers."""
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.close()
    return db


def test_locked_file_is_retried_briefly_then_errors(db: Path) -> None:
    _rollback_journal_copy(db)
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        started = time.perf_counter()
        with pytest.raises(ToolError, match="busy"):
            run_query(db, queries.top_games)
        elapsed = time.perf_counter() - started
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    # Retried, but never blocked for long. About 1.1 s on Linux and 2.5 s on Windows, where
    # SQLite's busy waits are coarser; the bound leaves room for a slow CI machine.
    assert 0.5 < elapsed < 5.0


def test_lock_released_during_retries_succeeds(db: Path) -> None:
    _rollback_journal_copy(db)
    holder = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN EXCLUSIVE")

    def release() -> None:
        time.sleep(0.25)
        holder.execute("ROLLBACK")

    thread = threading.Thread(target=release)
    thread.start()
    try:
        result = run_query(db, queries.top_games)
    finally:
        thread.join()
        holder.close()
    assert [g["game_id"] for g in result["games"]] == [BETA, ALPHA, GAMMA]


def test_other_database_errors_are_not_retried(tmp_path: Path) -> None:
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"this is not a database" * 100)
    with pytest.raises(ToolError, match="database error"):
        run_query(junk, queries.top_games)


# --- descriptions -------------------------------------------------------------------------------


async def _listing(db: Path, version: str) -> list[tuple[str, str, str]]:
    async with Client(build_server(db, version)) as client:
        tools = (await client.list_tools()).tools
        return [
            (t.name, t.description or "", json.dumps(t.input_schema, sort_keys=True)) for t in tools
        ]


def test_v1_and_v2_differ_only_in_descriptions(db: Path) -> None:
    v1 = asyncio.run(_listing(db, "v1"))
    v2 = asyncio.run(_listing(db, "v2"))
    assert [(n, s) for n, _, s in v1] == [(n, s) for n, _, s in v2]
    assert [d for _, d, _ in v1] == [V1[n] for n, _, _ in v1]
    assert [d for _, d, _ in v2] == [V2[n] for n, _, _ in v2]
    assert all(V1[name] != V2[name] for name in V1)
    assert set(DESCRIPTIONS) == {"v1", "v2"}


def test_unknown_descriptions_version_is_refused(db: Path) -> None:
    with pytest.raises(ValueError, match="v3"):
        build_server(db, "v3")


# --- the command line ---------------------------------------------------------------------------


def test_main_needs_an_existing_database(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        mcp_main.main(["--db", str(tmp_path / "missing.db")])
    assert exc.value.code == 2


def test_main_builds_the_chosen_server_and_runs_stdio(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[tuple[Path, str, str]] = []

    class FakeServer:
        def __init__(self, path: Path, version: str) -> None:
            self.path, self.version = path, version

        def run(self, transport: str) -> None:
            ran.append((self.path, self.version, transport))

    monkeypatch.setattr(mcp_main, "build_server", FakeServer)
    mcp_main.main(["--db", str(db), "--descriptions", "v1"])
    assert ran == [(db, "v1", "stdio")]


def test_stdio_subprocess_answers_and_does_not_inherit_the_api_key(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real thing: `python -m marketintel.mcp` as a subprocess, spoken to over stdio."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-must-not-leak")

    async def run() -> tuple[list[str], str]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "marketintel.mcp", "--db", str(db), "--descriptions", "v1"],
        )
        async with Client(params) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool("search_games", {"query": "alpha"})
            return names, result.content[0].text  # type: ignore[union-attr]

    names, text = asyncio.run(run())
    assert names == ["search_games", "game_history", "top_games", "compare_games"]
    assert json.loads(text)["games"][0]["game_id"] == ALPHA
    # The SDK's default child environment is an allow-list that has no API key in it.
    from mcp.client.stdio import get_default_environment

    assert "ANTHROPIC_API_KEY" not in get_default_environment()


def test_fixture_times_are_what_the_docstring_says() -> None:
    assert NOW - T0 == 84 * 3600
