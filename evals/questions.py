"""The question set: loading it, filling in names, and computing the answer key.

How it works
------------
``questions.toml`` holds the measured set: 25 questions plus a hard tier (``hard-01`` to
``hard-09``: answers that are "unknown", names that are part of another game's name, windows,
genre sub-matching), added after the 25 proved too easy to tell the tool descriptions apart.
``questions_hard.toml`` holds the hard set (19 questions, ``hx-01`` to ``hx-19``), written and
committed before any run on it: answers that are "unknown", look-alike names, several steps,
two tools combined, ranges and aggregates. Choose with ``--questions core|hard|all`` (default
``core``, the measured 34). Each one names its games by Roblox universe id and carries its own SQL for the expected answer. Nothing real is stored in git: at run time
:func:`prepare` opens the snapshot read-only and

1. reads "now", the newest Roblox sample (``MAX(observed_at)``), never the wall clock, so the
   same snapshot always gives the same answer key;
2. fills each game's newest name into the question text (``{g1}``, ``{g2}``, ...);
3. runs the question's SQL to get the expected value. For a game answer it also looks up the
   game's universe_id and place_id, because the grader accepts any of the three ids.

The SQL here is deliberately written apart from ``src/marketintel/mcp/queries.py``: if the
server had a bug, an answer key computed by the server would share it and hide it.
"""

from __future__ import annotations

import sqlite3
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

QUESTIONS_FILE = Path(__file__).with_name("questions.toml")
HARD_FILE = Path(__file__).with_name("questions_hard.toml")
QUESTION_SETS: dict[str, tuple[Path, ...]] = {
    "core": (QUESTIONS_FILE,),
    "hard": (HARD_FILE,),
    "all": (QUESTIONS_FILE, HARD_FILE),
}

AnswerType = Literal["number", "game", "games", "date"]
ANSWER_TYPES: tuple[AnswerType, ...] = ("number", "game", "games", "date")
KINDS = ("current", "peak", "compare", "history", "ranking")


@dataclass(frozen=True)
class Question:
    """One question as written in the TOML file (no real names, no expected value)."""

    id: str
    kind: str
    text: str
    answer: AnswerType
    sql: str
    games: tuple[int, ...] = ()  # universe ids, in {g1}, {g2}, ... order
    params: dict[str, str] = field(default_factory=dict)
    tolerance_abs: float = 0.0
    tolerance_rel: float = 0.0
    allow_unknown: bool = False  # the right answer is "unknown" when the SQL finds no value


@dataclass(frozen=True)
class GameIds:
    """The three ids the grader accepts for one game."""

    game_id: int
    universe_id: int | None
    place_id: int | None

    def accepts(self, value: int) -> bool:
        return value in {self.game_id, self.universe_id, self.place_id}


@dataclass(frozen=True)
class Prepared:
    """A question made ready for one snapshot: real text and its expected answer."""

    question: Question
    text: str  # with real names: goes to the model and to the private report only
    names: tuple[str, ...]  # the names that were filled in (private)
    expected: float | str | list[GameIds] | None  # None: the snapshot cannot answer it


def load_questions(path: Path = QUESTIONS_FILE) -> list[Question]:
    """Read and check the TOML file. A malformed question fails loudly, before any API call."""
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    questions = []
    for item in raw.get("question", []):
        answer = item["answer"]
        if answer not in ANSWER_TYPES:
            raise ValueError(f"{item['id']}: unknown answer type {answer!r}")
        if item["kind"] not in KINDS:
            raise ValueError(f"{item['id']}: unknown kind {item['kind']!r}")
        questions.append(
            Question(
                id=item["id"],
                kind=item["kind"],
                text=item["text"],
                answer=answer,
                sql=item["sql"],
                games=tuple(int(u) for u in item.get("games", [])),
                params={str(k): str(v) for k, v in item.get("params", {}).items()},
                tolerance_abs=float(item.get("tolerance_abs", 0)),
                tolerance_rel=float(item.get("tolerance_rel", 0)),
                allow_unknown=bool(item.get("allow_unknown", False)),
            )
        )
    ids = [q.id for q in questions]
    if len(set(ids)) != len(ids):
        raise ValueError("question ids must be unique")
    return questions


def open_snapshot(path: Path) -> sqlite3.Connection:
    """Open the snapshot read-only (the harness never writes to it)."""
    if not path.is_file():
        raise FileNotFoundError(f"snapshot not found: {path}")
    conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def snapshot_now(conn: sqlite3.Connection) -> int:
    """The snapshot's "now": its newest Roblox sample."""
    row = conn.execute(
        "SELECT MAX(observed_at) FROM player_samples WHERE source = 'roblox'"
    ).fetchone()
    if row is None or row[0] is None:
        raise ValueError("the snapshot has no Roblox samples")
    return int(row[0])


def _latest_name(conn: sqlite3.Connection, universe_id: int) -> str:
    row = conn.execute(
        "SELECT m.name FROM game_metadata m JOIN games g ON g.game_id = m.game_id"
        " WHERE g.universe_id = ? AND m.source = 'roblox' AND m.name IS NOT NULL"
        " ORDER BY m.ingested_at DESC LIMIT 1",
        (universe_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"no Roblox name for universe id {universe_id} in the snapshot")
    return str(row[0])


def _game_ids(conn: sqlite3.Connection, game_id: int) -> GameIds:
    row = conn.execute(
        "SELECT game_id, universe_id, place_id FROM games WHERE game_id = ?", (game_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"expected game {game_id} is not in the games table")
    return GameIds(int(row[0]), row[1], row[2])


def sql_params(question: Question, now: int) -> dict[str, Any]:
    params: dict[str, Any] = {"now": now, **question.params}
    for i, universe_id in enumerate(question.games, start=1):
        params[f"u{i}"] = universe_id
    return params


def expected_value(
    conn: sqlite3.Connection, question: Question, now: int
) -> float | str | list[GameIds] | None:
    """Run the question's own SQL. None means the snapshot has no answer (reported, not graded)."""
    rows = conn.execute(question.sql, sql_params(question, now)).fetchall()
    if question.answer == "games":
        return [_game_ids(conn, int(r[0])) for r in rows] if rows else None
    if not rows or rows[0][0] is None:
        return None
    value = rows[0][0]
    if question.answer == "game":
        return [_game_ids(conn, int(value))]
    if question.answer == "date":
        return str(value)
    return float(value)


def prepare(conn: sqlite3.Connection, question: Question, now: int) -> Prepared:
    names = tuple(_latest_name(conn, u) for u in question.games)
    fill: dict[str, Any] = dict(question.params)
    for i, (universe_id, name) in enumerate(zip(question.games, names, strict=True), start=1):
        fill[f"g{i}"] = name
        fill[f"u{i}"] = universe_id
    return Prepared(
        question, question.text.format(**fill), names, expected_value(conn, question, now)
    )


def load_set(name: str) -> list[Question]:
    """The questions of one set (``core``, ``hard`` or ``all``), with ids unique across files."""
    if name not in QUESTION_SETS:
        raise ValueError(f"unknown question set {name!r}")
    questions = [q for path in QUESTION_SETS[name] for q in load_questions(path)]
    ids = [q.id for q in questions]
    if len(set(ids)) != len(ids):
        raise ValueError("question ids must be unique across files")
    return questions
