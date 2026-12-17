"""The evaluation's answer parser, grader, cost maths and budget, plus the import guard.

Pure functions only: no database, no model, no network.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from evals.grading import Grade, answer_line, grade, parse_answer, within
from evals.harness import Budget, BudgetExceeded
from evals.model import MODELS, TokenCount, cost_usd
from evals.questions import GameIds, Prepared, Question, load_questions, load_set

SRC = Path(__file__).resolve().parents[2] / "src" / "marketintel"


def _prepared(answer: str, expected: object, **tol: float) -> Prepared:
    q = Question(id="q", kind="peak", text="?", answer=answer, sql="SELECT 1", **tol)  # type: ignore[arg-type]
    return Prepared(q, "?", (), expected)  # type: ignore[arg-type]


GAME_A = GameIds(game_id=7, universe_id=1007, place_id=2007)
GAME_B = GameIds(game_id=8, universe_id=1008, place_id=None)


# --- finding and parsing the ANSWER line ---------------------------------------------------------


def test_the_last_answer_line_wins() -> None:
    text = "Thinking...\nANSWER: 5\nWait, that was the old figure.\nanswer:  12 \n"
    assert answer_line(text) == "12"
    assert answer_line("no line here") is None
    assert answer_line("The ANSWER: 5 is in the middle") is None  # must start the line


@pytest.mark.parametrize(
    ("value", "answer", "parsed"),
    [
        ("12345", "number", 12345),
        ("-3", "number", -3),
        ("123.4", "number", 123.4),
        ("**42**", "number", 42),
        ("`42`.", "number", 42),
        ("1,234", "number", None),  # the prompt says no commas
        ("about 40", "number", None),
        ("1e5", "number", None),
        ("42", "game", 42),
        ("game 42", "game", None),
        ("42, 7,19", "games", [42, 7, 19]),
        ("42;7", "games", None),
        ("2026-12-12", "date", "2026-12-12"),
        ("2026-02-30", "date", None),
        ("12/12/2026", "date", None),
    ],
)
def test_parse_answer(value: str, answer: str, parsed: object) -> None:
    assert parse_answer(value, answer) == parsed  # type: ignore[arg-type]


# --- grading ----------------------------------------------------------------------------------


def test_number_within_absolute_or_relative_tolerance() -> None:
    exact = _prepared("number", 100.0)
    assert grade(exact, "ANSWER: 100").correct
    assert grade(exact, "ANSWER: 101").failure == "wrong_value"
    rel = _prepared("number", 1000.0, tolerance_rel=0.01)
    assert grade(rel, "ANSWER: 1009.9").correct
    assert not grade(rel, "ANSWER: 1011").correct
    absolute = _prepared("number", 10.0, tolerance_abs=2)
    assert grade(absolute, "ANSWER: 8").correct
    assert within(5, 5, 0, 0)


def test_game_accepts_any_of_its_three_ids() -> None:
    p = _prepared("game", [GAME_A])
    for value in ("7", "1007", "2007"):
        assert grade(p, f"ANSWER: {value}").correct
    assert grade(p, "ANSWER: 8").failure == "wrong_game"


def test_games_must_match_in_order_and_length() -> None:
    p = _prepared("games", [GAME_A, GAME_B])
    assert grade(p, "ANSWER: 1007,8").correct
    assert grade(p, "ANSWER: 8,7").failure == "wrong_game"
    assert grade(p, "ANSWER: 7").failure == "wrong_game"
    assert grade(p, "ANSWER: 7,8,9").failure == "wrong_game"


def test_date_must_match_exactly() -> None:
    p = _prepared("date", "2026-12-12")
    assert grade(p, "ANSWER: 2026-12-12").correct
    assert grade(p, "ANSWER: 2026-12-13").failure == "wrong_date"


def test_format_failures_have_their_own_labels() -> None:
    p = _prepared("number", 100.0)
    assert grade(p, "It is 100.").failure == "no_answer_line"
    result = grade(p, "ANSWER: 1,00")
    assert (result.failure, result.answer_text, result.parsed) == (
        "unparseable_answer",
        "1,00",
        None,
    )
    assert grade(p, "ANSWER: unknown").failure == "answered_unknown"
    assert grade(_prepared("number", None), "ANSWER: 1").failure == "no_expected"


# --- cost and budget --------------------------------------------------------------------------


def test_cost_per_million_tokens() -> None:
    # $0.10 per million input and $0.50 per million output, for prompts up to 100K tokens.
    assert cost_usd(TokenCount(input=100_000)) == pytest.approx(0.01)
    assert cost_usd(TokenCount(output=1_000_000)) == pytest.approx(0.50)
    assert cost_usd(TokenCount(input=2_000, output=500)) == pytest.approx(0.00045)


def test_cache_writes_and_reads_are_priced_relative_to_input() -> None:
    assert cost_usd(TokenCount(cache_write=80_000)) == pytest.approx(0.08 * 0.10 * 1.25)
    assert cost_usd(TokenCount(cache_read=80_000)) == pytest.approx(0.08 * 0.10 * 0.10)


def test_haiku_4_5_prices_and_no_long_prompt_rate() -> None:
    spec = MODELS["claude-haiku-4-5"]
    assert cost_usd(TokenCount(input=1_000_000), spec) == pytest.approx(1.00)
    assert cost_usd(TokenCount(output=1_000_000), spec) == pytest.approx(5.00)
    assert cost_usd(TokenCount(cache_read=1_000_000), spec) == pytest.approx(0.10)
    # One price at every prompt size: 150K input is still $1 per million.
    assert cost_usd(TokenCount(input=150_000), spec) == pytest.approx(0.15)
    # The default is still Haiku 5.5.
    assert cost_usd(TokenCount(input=1_000_000)) == cost_usd(
        TokenCount(input=1_000_000), MODELS["claude-haiku-5-5"]
    )


def test_prompts_over_100k_tokens_use_the_long_price() -> None:
    at_limit = TokenCount(input=100_000, output=1_000)
    assert cost_usd(at_limit) == pytest.approx(0.1 * 0.10 + 0.001 * 0.50)
    # Cache reads count towards the prompt size, and the whole request moves to the long price.
    over = TokenCount(input=60_000, cache_read=40_001, output=1_000)
    expected = (60_000 * 0.50 + 40_001 * 0.50 * 0.10 + 1_000 * 2.50) / 1_000_000
    assert cost_usd(over) == pytest.approx(expected)


def test_token_counts_add_up() -> None:
    total = TokenCount(1, 2, 3, 4) + TokenCount(10, 20, 30, 40)
    assert total == TokenCount(11, 22, 33, 44)


def test_budget_stops_only_once_passed() -> None:
    budget = Budget(limit_usd=0.01)
    budget.add(0.01)
    budget.check()  # equal is not "passed"
    budget.add(0.0001)
    with pytest.raises(BudgetExceeded, match=r"\$0\.01"):
        budget.check()


# --- the question file ------------------------------------------------------------------------


def test_question_file_has_the_25_and_the_hard_tier_without_real_names() -> None:
    questions = load_questions()
    assert len(questions) == 34  # the 25, then the hard tier hard-01 to hard-09
    kinds = [q.kind for q in questions[:25]]
    assert {k: kinds.count(k) for k in set(kinds)} == {
        "current": 5,
        "peak": 5,
        "compare": 5,
        "history": 5,
        "ranking": 5,
    }
    assert [q.id for q in questions[25:]] == [f"hard-0{n}" for n in range(1, 10)]
    for q in questions:
        # Every game is named through a {gN} placeholder that has a universe id behind it.
        for n in re.findall(r"\{g(\d)\}", q.text):
            assert int(n) <= len(q.games), q.id
        assert "queries" not in q.sql  # the answer key does not reuse the server's code
        assert "predict" not in q.text.lower() and "will " not in q.text.lower()


def test_malformed_question_files_are_refused(tmp_path: Path) -> None:
    bad = tmp_path / "q.toml"
    bad.write_text('[[question]]\nid="a"\nkind="peak"\ntext="?"\nanswer="colour"\nsql="SELECT 1"\n')
    with pytest.raises(ValueError, match="answer type"):
        load_questions(bad)
    bad.write_text(
        '[[question]]\nid="a"\nkind="trend"\ntext="?"\nanswer="number"\nsql="SELECT 1"\n'
    )
    with pytest.raises(ValueError, match="kind"):
        load_questions(bad)
    one = 'id="a"\nkind="peak"\ntext="?"\nanswer="number"\nsql="SELECT 1"\n'
    bad.write_text(f"[[question]]\n{one}[[question]]\n{one}")
    with pytest.raises(ValueError, match="unique"):
        load_questions(bad)


# --- the product never calls an AI service --------------------------------------------------


def test_no_module_in_the_product_imports_anthropic() -> None:
    """The harness may use the Anthropic SDK; the product (src/marketintel) never may."""
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(n == "anthropic" or n.startswith("anthropic.") for n in names):
                offenders.append(str(path.relative_to(SRC)))
    assert offenders == []
    assert len(list(SRC.rglob("*.py"))) > 50  # the scan really looked at the package


# --- "unknown" answers (allow_unknown) -------------------------------------------------------------


def _unknown_question(expected: object, answer: str = "number") -> Prepared:
    q = Question(
        id="h",
        kind="current",
        text="?",
        answer=answer,
        sql="SELECT 1",
        allow_unknown=True,  # type: ignore[arg-type]
    )
    return Prepared(q, "?", (), expected)  # type: ignore[arg-type]


def test_unknown_is_right_when_allowed_and_the_sql_found_nothing() -> None:
    assert grade(_unknown_question(None), "ANSWER: unknown") == Grade(True, None, "unknown", None)
    assert grade(_unknown_question(None), "ANSWER: **Unknown**.").correct  # light clean-up


def test_a_number_where_unknown_is_right_is_should_be_unknown() -> None:
    guessed = grade(_unknown_question(None), "ANSWER: 4200")
    assert guessed == Grade(False, "should_be_unknown", "4200", 4200)
    # Even a malformed guess is labelled by what went wrong first: it should have said unknown.
    assert grade(_unknown_question(None), "ANSWER: 4,200").failure == "should_be_unknown"
    assert grade(_unknown_question(None, "game"), "ANSWER: 42").failure == "should_be_unknown"


def test_allow_unknown_with_an_answer_in_the_data_is_graded_normally() -> None:
    # A later snapshot that can answer the question grades it like any other.
    assert grade(_unknown_question(42.0), "ANSWER: 42").correct
    assert grade(_unknown_question(42.0), "ANSWER: 41").failure == "wrong_value"
    assert grade(_unknown_question(42.0), "ANSWER: unknown").failure == "answered_unknown"


def test_unknown_is_never_right_without_allow_unknown() -> None:
    assert grade(_prepared("number", None), "ANSWER: unknown").failure == "answered_unknown"
    assert grade(_prepared("number", 5.0), "ANSWER: unknown").failure == "answered_unknown"
    assert grade(_prepared("number", None), "ANSWER: 5").failure == "no_expected"


def test_question_sets_core_hard_and_all() -> None:
    core, hard, every = load_set("core"), load_set("hard"), load_set("all")
    assert len(core) == 34 and len(hard) == 19 and len(every) == 53
    assert [q.id for q in core if q.allow_unknown] == ["hard-01", "hard-02"]
    assert [q.id for q in hard] == [f"hx-{n:02d}" for n in range(1, 20)]
    assert [q.id for q in hard if q.allow_unknown] == ["hx-01", "hx-02", "hx-03", "hx-04"]
    # The set is spread over all five kinds (none is a "hard" kind of its own).
    assert {q.kind for q in hard} == {"current", "peak", "compare", "history", "ranking"}
    for q in hard:
        for n in re.findall(r"\{g(\d)\}", q.text):
            assert int(n) <= len(q.games), q.id
        assert "queries" not in q.sql
        assert "predict" not in q.text.lower() and "will " not in q.text.lower()
    with pytest.raises(ValueError, match="unknown question set"):
        load_set("easy")
