"""A read-only MCP server over a Market Intel database.

How it works
------------
MCP (Model Context Protocol) is a standard way for an AI application to discover and call tools.
This module offers four tools (``search_games``, ``game_history``, ``top_games``,
``compare_games``) over stdio, built with the official Python MCP SDK. Any MCP client can use
them; ``evals/`` uses them to measure how well a model answers market questions.

The tool never calls an AI service itself: it only answers when an AI application asks.

Safety, in order of importance:

* **Read-only, three times over.** The database is opened with SQLite's ``mode=ro`` URI (the
  file cannot be written through this connection), ``PRAGMA query_only`` is set as well, and no
  code path here contains a write. Nothing here starts collection or touches scheduled tasks.
* **Never in the collector's way.** A fresh connection is opened for each tool call and closed
  straight after, so no read transaction stays open between calls (a long-lived reader would
  stop SQLite from checkpointing the collector's write-ahead log). If the file is briefly
  locked, the whole call (open and query) is retried a few times, a second or two in total, and
  then gives up with an error; it never waits on the collector for long.
* **Validated inputs, parameterized SQL.** Each parameter has a type and bounds that the SDK
  checks before the function runs (a bad value comes back to the model as an error), and the
  queries in :mod:`marketintel.mcp.queries` only use ``?`` placeholders.
* **Errors the model can act on.** Unknown games, bad input and database trouble are raised as
  ``ToolError``, which the SDK sends back as a result with ``is_error`` set, so the model can
  read the reason and try again instead of the conversation ending.
* **Same tools, different words.** ``build_server(db, "v1")`` and ``build_server(db, "v2")``
  register exactly the same functions and schemas; only the descriptions (from
  :mod:`marketintel.mcp.descriptions`) differ. That is what makes the v1/v2 evaluation fair.
* **Roblox data only, nothing about people.** See :mod:`marketintel.mcp.queries`.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from marketintel.mcp import queries
from marketintel.mcp.descriptions import DESCRIPTIONS

# Lock handling: 4 attempts, SQLite itself waits up to 0.1 s per attempt, and we pause
# 0.1 + 0.2 + 0.4 s in between, plus SQLite's own short waits. Measured worst case: about 1.1 s
# on Linux and about 2.5 s on the owner's Windows PC, then an error instead of a hang.
LOCK_RETRIES = 4  # attempts before giving up on a locked file
LOCK_BACKOFF_S = 0.1  # first pause; doubled after each attempt
BUSY_TIMEOUT_MS = 100  # how long SQLite itself waits on a lock per attempt

INSTRUCTIONS = (
    "Read-only player-count history of Roblox games, sampled by Market Intel since 2026-12-07. "
    "Times are UTC."
)

# Every tool only reads, and calling it twice gives the same answer. Clients may use these
# hints to skip confirmation prompts.
READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open the database so that it cannot be written. Raises ``sqlite3.Error`` on a lock.

    The URI ``mode=ro`` makes SQLite itself refuse every write on this connection, and
    ``PRAGMA query_only`` is a second, independent refusal.
    """
    if not db_path.is_file():
        # Checked first: with a plain path SQLite would create an empty file; with mode=ro it
        # fails, but with a less helpful message.
        raise ToolError(f"database not found: {db_path}")
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        # Opening is lazy; touching the schema surfaces a lock here rather than mid-query.
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
    except BaseException:
        conn.close()
        raise
    return conn


def _is_lock(exc: sqlite3.Error) -> bool:
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def run_query(db_path: Path, query: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
    """Run one query on a fresh read-only connection, retrying a lock briefly.

    The connection is closed before this returns, whatever happens, so no reader is left open.
    """
    delay = LOCK_BACKOFF_S
    for attempt in range(1, LOCK_RETRIES + 1):
        try:
            conn = open_readonly(db_path)
            try:
                return query(conn, *args)
            finally:
                conn.close()
        except queries.NotFound as exc:
            raise ToolError(str(exc)) from exc
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        except sqlite3.Error as exc:
            if not _is_lock(exc):
                raise ToolError(f"database error: {exc}") from exc
            if attempt == LOCK_RETRIES:
                raise ToolError("the database is busy; try again in a moment") from exc
        time.sleep(delay)
        delay *= 2
    raise AssertionError("unreachable")  # pragma: no cover


# Parameter types. The SDK turns these into the JSON schema the model sees and validates every
# call against them, so the query functions only ever receive values inside these bounds.
# The upper bound is SQLite's largest integer: a bigger number cannot be an id, and passing it to
# SQLite would fail with an OverflowError instead of a readable "not found".
GameId = Annotated[
    int,
    Field(ge=1, le=queries.SQLITE_MAX_INT, description="Market Intel game_id (from search_games)."),
]
Days = Annotated[int | None, Field(ge=1, le=queries.MAX_DAYS, description="Window in days.")]
Limit = Annotated[int, Field(ge=1, le=queries.MAX_LIMIT, description="Maximum rows.")]


def build_server(db_path: Path, descriptions: str = "v2") -> MCPServer:
    """The MCP server for one database file, with the chosen version of the tool descriptions."""
    if descriptions not in DESCRIPTIONS:
        raise ValueError(f"unknown descriptions version {descriptions!r}")
    text = DESCRIPTIONS[descriptions]
    server = MCPServer(name="market-intel", instructions=INSTRUCTIONS)

    def search_games(
        query: Annotated[
            str, Field(min_length=1, max_length=100, description="Part of a game name, or an id.")
        ],
        limit: Limit = 10,
    ) -> dict[str, Any]:
        return run_query(db_path, queries.search_games, query, limit)

    def game_history(
        game_id: GameId,
        days: Annotated[
            int, Field(ge=1, le=queries.MAX_DAYS, description="Daily rows to return.")
        ] = 14,
    ) -> dict[str, Any]:
        return run_query(db_path, queries.game_history, game_id, days)

    def top_games(
        metric: Annotated[
            Literal["current", "peak", "average"], Field(description="What to rank by.")
        ] = "current",
        days: Days = None,
        genre: Annotated[str | None, Field(max_length=60, description="Genre filter.")] = None,
        limit: Limit = 10,
    ) -> dict[str, Any]:
        return run_query(db_path, queries.top_games, metric, days, genre, limit)

    def compare_games(
        game_ids: Annotated[
            list[Annotated[int, Field(ge=1, le=queries.SQLITE_MAX_INT)]],
            Field(min_length=2, max_length=queries.MAX_COMPARE, description="2 to 5 game_ids."),
        ],
        days: Days = None,
    ) -> dict[str, Any]:
        return run_query(db_path, queries.compare_games, game_ids, days)

    for fn in (search_games, game_history, top_games, compare_games):
        server.add_tool(fn, description=text[fn.__name__], annotations=READ_ONLY)
    return server
