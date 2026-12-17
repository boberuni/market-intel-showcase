"""Reading the model's final answer and deciding whether it is right.

How it works
------------
The harness's system prompt asks the model to end with one line ``ANSWER: <value>``. This module

* finds the **last** such line (a model may think aloud and correct itself first) and parses it
  by the question's answer type. A value that does not follow the stated format is
  *unparseable*: it counts as wrong, under its own failure label, so a format problem is never
  mistaken for a wrong number;
* compares the parsed value with the expected one: numbers within the question's absolute or
  relative tolerance, a game by any of its three ids, a list of games in order, a date exactly.

Only light clean-up is done before parsing: surrounding spaces, Markdown bold or code marks and
one trailing full stop. Thousands separators are **not** accepted, because the prompt says
"plain digits, no commas" and the point is to measure whether the model follows it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from evals.questions import AnswerType, GameIds, Prepared

ANSWER_LINE = re.compile(r"^\s*ANSWER:\s*(.*?)\s*$", re.IGNORECASE | re.MULTILINE)
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
INTEGER = re.compile(r"\d+")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

Parsed = float | int | str | list[int]


@dataclass(frozen=True)
class Grade:
    correct: bool
    # None when correct; otherwise one of: no_answer_line, unparseable_answer,
    # answered_unknown, should_be_unknown, no_expected, wrong_value, wrong_game, wrong_date (the harness adds
    # turn_cap, tool_error and others).
    failure: str | None
    answer_text: str | None  # what followed "ANSWER:", as written
    parsed: Parsed | None


def answer_line(text: str) -> str | None:
    """The value after the last ``ANSWER:`` line, or None if there is no such line."""
    matches = ANSWER_LINE.findall(text)
    return matches[-1] if matches else None


def _clean(value: str) -> str:
    """Drop Markdown marks and one full stop around the value: ``**42**``, ```42`.`` -> 42."""
    value = value.strip().removesuffix(".").strip("*` ")
    return value.removesuffix(".")


def parse_answer(value: str, answer: AnswerType) -> Parsed | None:
    """Parse one answer value by type. None means it does not follow the format."""
    value = _clean(value)
    if answer == "number":
        if not NUMBER.fullmatch(value):
            return None
        number = float(value)
        return int(number) if number.is_integer() else number
    if answer == "game":
        return int(value) if INTEGER.fullmatch(value) else None
    if answer == "games":
        parts = [p.strip() for p in value.split(",")]
        if not parts or not all(INTEGER.fullmatch(p) for p in parts):
            return None
        return [int(p) for p in parts]
    if not DATE.fullmatch(value):
        return None
    try:
        date.fromisoformat(value)
    except ValueError:
        return None
    return value


def within(actual: float, expected: float, tol_abs: float, tol_rel: float) -> bool:
    """True if ``actual`` is within either tolerance of ``expected``."""
    diff = abs(actual - expected)
    return diff <= tol_abs or diff <= tol_rel * abs(expected)


def grade(prepared: Prepared, final_text: str) -> Grade:
    """Grade the model's final text against the prepared question's expected answer."""
    q = prepared.question
    raw = answer_line(final_text)
    if raw is None:
        return Grade(False, "no_answer_line", None, None)
    expected = prepared.expected
    if _clean(raw).lower() == "unknown":
        # The prompt allows this when the data cannot answer. It is right only for a question
        # marked allow_unknown whose own SQL found no value (e.g. a game with no fresh sample);
        # otherwise it is a failure, but a different one from a malformed answer.
        if q.allow_unknown and expected is None:
            return Grade(True, None, raw, None)
        return Grade(False, "answered_unknown", raw, None)
    if q.allow_unknown and expected is None:
        # The data has no answer, yet the model gave one: it guessed or used a stale figure.
        return Grade(False, "should_be_unknown", raw, parse_answer(raw, q.answer))
    parsed = parse_answer(raw, q.answer)
    if parsed is None:
        return Grade(False, "unparseable_answer", raw, None)
    if expected is None:
        return Grade(False, "no_expected", raw, parsed)
    if q.answer == "number":
        assert isinstance(expected, float)
        assert isinstance(parsed, int | float)
        ok = within(float(parsed), expected, q.tolerance_abs, q.tolerance_rel)
        return Grade(ok, None if ok else "wrong_value", raw, parsed)
    if q.answer == "date":
        ok = parsed == expected
        return Grade(ok, None if ok else "wrong_date", raw, parsed)
    assert isinstance(expected, list)
    picks = [parsed] if isinstance(parsed, int) else parsed
    assert isinstance(picks, list)
    ok = _games_match(picks, expected)
    return Grade(ok, None if ok else "wrong_game", raw, parsed)


def _games_match(picks: list[int], expected: list[GameIds]) -> bool:
    return len(picks) == len(expected) and all(
        e.accepts(p) for p, e in zip(picks, expected, strict=True)
    )
