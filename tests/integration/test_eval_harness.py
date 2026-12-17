"""The evaluation harness end to end, with a fake model and the real MCP server in-process.

No key, no network and no real data: the model is a script of ``anthropic.types.Message``
objects, the server runs against the made-up database in ``tests/mcp_fixture.py``.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from anthropic.types import Message, TextBlock, ThinkingBlock, ToolUseBlock, Usage
from mcp import Client

from evals import compare as compare_cli
from evals import run as run_cli
from evals import secrets
from evals.harness import SYSTEM_PROMPT, TURN_CAP, Attempt, Budget, anthropic_tools, run_question
from evals.model import EFFORT, MODEL, MODELS, AnthropicModel
from evals.questions import (
    GameIds,
    Prepared,
    load_questions,
    load_set,
    open_snapshot,
    prepare,
    snapshot_now,
)
from evals.report import RunInfo, build_public, compare_reports, write_comparison, write_reports
from evals.run import prepare_all, run_eval, server_params
from evals.snapshot import describe, make_snapshot
from marketintel.mcp import queries
from marketintel.mcp.server import build_server, open_readonly

from ..mcp_fixture import ALPHA, BETA, GAMMA, NOW, STALE, build_fixture_db

# --- helpers ------------------------------------------------------------------------------------


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return build_fixture_db(tmp_path / "fixture.db")


def message(
    content: list[Any], stop_reason: str = "end_turn", tokens: tuple[int, int] = (1000, 200)
) -> Message:
    return Message(
        id="msg_fake",
        type="message",
        role="assistant",
        model=MODEL,
        content=content,
        stop_reason=stop_reason,  # type: ignore[arg-type]
        usage=Usage(input_tokens=tokens[0], output_tokens=tokens[1]),
    )


def thinking(text: str = "Let me look this up.") -> ThinkingBlock:
    return ThinkingBlock(type="thinking", thinking=text, signature="sig-opaque")


def tool_use(name: str, args: dict[str, Any], block_id: str = "toolu_1") -> ToolUseBlock:
    return ToolUseBlock(type="tool_use", id=block_id, name=name, input=args)


def text(value: str) -> TextBlock:
    return TextBlock(type="text", text=value)


Script = list[Message] | Callable[[list[dict[str, Any]]], Message]


class FakeModel:
    """Returns scripted messages, and remembers every request it was sent."""

    def __init__(self, script: Script) -> None:
        self.script = script
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Message:
        # A deep-enough copy: the harness keeps appending to the same list afterwards.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        if callable(self.script):
            return self.script(kwargs["messages"])
        return self.script[len(self.requests) - 1]


def prepared_for(db: Path, qid: str, games: tuple[int, ...] = (), **params: str) -> Prepared:
    """A real question from questions.toml, pointed at the fixture's games."""
    [question] = [q for q in load_questions() if q.id == qid]
    question = dataclasses.replace(
        question,
        games=games or tuple(1000 + g for g in (ALPHA, BETA, GAMMA))[: len(question.games)],
        params={**question.params, **params},
    )
    conn = open_snapshot(db)
    try:
        return prepare(conn, question, snapshot_now(conn))
    finally:
        conn.close()


async def ask(
    db: Path, model: FakeModel, prepared: Prepared, version: str = "v2", **kw: Any
) -> Attempt:
    async with Client(build_server(db, version)) as client:
        specs = anthropic_tools(await client.list_tools())
        return await run_question(model, client, specs, prepared, Budget(1.0), **kw)


# --- the answer key on the fixture --------------------------------------------------------------

# Worked out by hand from the layout in tests/mcp_fixture.py, with u1 = Alpha, u2 = Beta,
# u3 = Gamma, day = 2026-12-08 and genre = Strategy.
HAND_CHECKED: dict[str, object] = {
    "current-01": 240.0,
    "peak-01": 900.0,
    "peak-02": 900.0,
    "peak-03": 900.0,  # Alpha on 2026-12-08: 140, 900, 160, 170
    "compare-01": [ALPHA],  # peaks 900 vs 500
    "compare-02": [BETA],  # current 240 vs 360
    "compare-03": -120.0,
    "compare-04": [BETA],  # averages 220 vs 430
    "compare-05": [ALPHA],  # Beta never recorded visits: it gained an unknown number
    "history-01": 342.5,  # (140 + 900 + 160 + 170) / 4
    "history-02": "2026-12-08",
    "history-03": 2400.0,
    "history-04": "2026-12-07",
    "ranking-01": [BETA],
    "ranking-02": [ALPHA, BETA, STALE],  # 900, 500, 70 (Gamma has 50)
    "ranking-03": [BETA],
    "ranking-04": [BETA],
    "ranking-05": [BETA, GAMMA],  # only two Strategy games exist
}


def _simple(value: object) -> object:
    if isinstance(value, list):
        return [g.game_id for g in value if isinstance(g, GameIds)]
    return value


def test_every_question_sql_runs_on_the_fixture_and_matches_hand_checked_values(db: Path) -> None:
    # hard-09 asks about 2026-12-12, after the fixture's last sample (2026-12-10): no value.
    after_fixture = {"hard-09"}
    for question in load_questions():
        p = prepared_for(db, question.id, day="2026-12-08", genre="Strategy")
        if question.id in after_fixture:
            assert p.expected is None, question.id
            continue
        assert p.expected is not None, question.id
        if question.id in HAND_CHECKED:
            assert _simple(p.expected) == HAND_CHECKED[question.id], question.id


def test_answer_key_agrees_with_the_server_on_the_fixture(db: Path) -> None:
    """Two independent implementations of the same definitions give the same numbers."""
    conn = open_readonly(db)
    try:
        history = queries.game_history(conn, ALPHA, 60)
        top_peak = queries.top_games(conn, "peak", limit=3)["games"]
        top_now = queries.top_games(conn, "current", limit=1)["games"]
        strategy_avg = queries.top_games(conn, "average", 7, "Strategy", 1)["games"]
    finally:
        conn.close()
    assert _simple(prepared_for(db, "current-01").expected) == history["current_players"]
    assert _simple(prepared_for(db, "peak-01").expected) == history["peak_players"]
    assert _simple(prepared_for(db, "history-03").expected) == history["visits"]
    assert prepared_for(db, "history-02").expected == history["peak_at"][:10]
    assert prepared_for(db, "history-04").expected == history["first_sample_at"][:10]
    day = next(d for d in history["daily"] if d["date"] == "2026-12-08")
    assert _simple(prepared_for(db, "history-01", day="2026-12-08").expected) == day["avg_players"]
    assert _simple(prepared_for(db, "ranking-02").expected) == [g["game_id"] for g in top_peak]
    assert _simple(prepared_for(db, "ranking-01").expected) == [top_now[0]["game_id"]]
    assert _simple(prepared_for(db, "ranking-04", genre="Strategy").expected) == [
        strategy_avg[0]["game_id"]
    ]


def test_names_are_filled_in_at_run_time_and_ids_are_all_known(db: Path) -> None:
    p = prepared_for(db, "compare-01")
    assert p.names == ("[UPD] Alpha Tycoon", "Beta Defense")  # the newest names
    assert "[UPD] Alpha Tycoon" in p.text and "{g1}" not in p.text
    assert p.expected == [GameIds(ALPHA, 1001, 2001)]
    assert "1003" in prepared_for(db, "current-05", games=(1003,)).text


def test_a_question_the_snapshot_cannot_answer_is_not_asked(db: Path) -> None:
    p = prepared_for(db, "current-01", games=(1004,))  # the stale game: no current players
    assert p.expected is None
    model = FakeModel([])
    attempt = asyncio.run(ask(db, model, p))
    assert (attempt.scored, attempt.failure, model.requests) == (False, "no_expected", [])


def test_snapshot_must_exist_and_have_samples(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        open_snapshot(tmp_path / "missing.db")
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).execute(
        "CREATE TABLE player_samples (source TEXT, observed_at INTEGER)"
    ).connection.close()
    conn = open_snapshot(empty)
    with pytest.raises(ValueError, match="no Roblox samples"):
        snapshot_now(conn)
    conn.close()


# --- the loop -----------------------------------------------------------------------------------


def test_tool_loop_passes_thinking_back_and_answers(db: Path) -> None:
    first = message(
        [
            thinking(),
            tool_use("search_games", {"query": "alpha"}, "toolu_a"),
            tool_use("game_history", {"game_id": 0}, "toolu_b"),  # out of bounds: an error
        ],
        "tool_use",
    )
    final = message([thinking("Done."), text("Alpha has 240 players.\nANSWER: 240")])
    model = FakeModel([first, final])
    attempt = asyncio.run(ask(db, model, prepared_for(db, "current-01")))

    assert attempt.correct and attempt.failure is None
    assert (attempt.turns, attempt.tool_calls, attempt.tool_errors) == (2, 2, 1)
    assert attempt.tokens.input == 2000 and attempt.tokens.output == 400
    assert attempt.cost_usd == pytest.approx(2 * (1000 * 0.10 + 200 * 0.50) / 1e6)
    second = model.requests[1]["messages"]
    # The assistant turn is the response content itself, thinking block and signature included.
    assert second[1] == {"role": "assistant", "content": first.content}
    assert second[1]["content"][0].signature == "sig-opaque"
    # Both results come back in ONE user message, in order, the failed one marked.
    results = second[2]["content"]
    assert second[2]["role"] == "user" and len(results) == 2
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b"]
    assert [r["is_error"] for r in results] == [False, True]
    assert json.loads(results[0]["content"])["games"][0]["game_id"] == ALPHA
    assert attempt.calls[1].error_text and "game_id" in attempt.calls[1].error_text


def test_request_settings_are_fixed_and_identical_across_versions(db: Path) -> None:
    requests = {}
    for version in ("v1", "v2"):
        model = FakeModel([message([text("ANSWER: 240")])])
        asyncio.run(ask(db, model, prepared_for(db, "current-01"), version))
        requests[version] = model.requests[0]
    for version, req in requests.items():
        assert req["model"] == MODEL == "claude-haiku-5-5"
        assert req["output_config"] == {"effort": EFFORT} == {"effort": "medium"}
        assert req["system"] == SYSTEM_PROMPT
        assert not {"temperature", "thinking", "tool_choice", "budget_tokens"} & set(req)
        assert req["messages"][-1]["role"] == "user"  # never an assistant prefill
        assert [t["name"] for t in req["tools"]] == [
            "search_games",
            "game_history",
            "top_games",
            "compare_games",
        ], version
    v1, v2 = requests["v1"], requests["v2"]
    assert v1["messages"] == v2["messages"]
    assert [t["input_schema"] for t in v1["tools"]] == [t["input_schema"] for t in v2["tools"]]
    assert [t["description"] for t in v1["tools"]] != [t["description"] for t in v2["tools"]]


@pytest.mark.parametrize(
    ("stop_reason", "failure"),
    [
        ("refusal", "refusal"),
        ("max_tokens", "max_tokens"),
        ("model_context_window_exceeded", "model_context_window_exceeded"),
    ],
)
def test_stop_reason_is_checked_before_the_content(
    db: Path, stop_reason: str, failure: str
) -> None:
    # The content even carries a correct-looking answer: it must not be read.
    model = FakeModel([message([text("ANSWER: 240")], stop_reason)])
    attempt = asyncio.run(ask(db, model, prepared_for(db, "current-01")))
    assert (attempt.correct, attempt.failure, attempt.turns) == (False, failure, 1)


def test_turn_cap_ends_a_model_that_never_stops_calling_tools(db: Path) -> None:
    model = FakeModel(lambda _: message([tool_use("top_games", {})], "tool_use"))
    attempt = asyncio.run(ask(db, model, prepared_for(db, "current-01"), turn_cap=3))
    assert (attempt.failure, attempt.turns, attempt.tool_calls) == ("turn_cap", 3, 3)
    assert TURN_CAP == 8


def test_pause_turn_is_continued(db: Path) -> None:
    model = FakeModel([message([thinking()], "pause_turn"), message([text("ANSWER: 240")])])
    attempt = asyncio.run(ask(db, model, prepared_for(db, "current-01")))
    assert attempt.correct and attempt.turns == 2


@pytest.mark.parametrize(
    ("final", "failure"),
    [
        ("Alpha has 240 players.", "no_answer_line"),
        ("ANSWER: 2,40", "unparseable_answer"),
        ("ANSWER: unknown", "answered_unknown"),
        ("ANSWER: 241", "wrong_value"),
    ],
)
def test_failure_labels(db: Path, final: str, failure: str) -> None:
    model = FakeModel([message([text(final)])])
    attempt = asyncio.run(ask(db, model, prepared_for(db, "current-01")))
    assert (attempt.correct, attempt.failure) == (False, failure)


def test_wrong_answer_after_a_failed_tool_call_is_labelled_tool_error(db: Path) -> None:
    model = FakeModel(
        [
            message([tool_use("no_such_tool", {"x": 1})], "tool_use"),
            message([text("ANSWER: 1")]),  # wrong: Beta (game 2) has the most players
        ]
    )
    attempt = asyncio.run(ask(db, model, prepared_for(db, "ranking-01")))
    assert attempt.calls[0].is_error  # an unknown tool is reported to the model, not raised
    assert (attempt.correct, attempt.failure) == (False, "tool_error")


def test_a_tool_error_does_not_spoil_a_right_answer(db: Path) -> None:
    model = FakeModel(
        [
            message([tool_use("no_such_tool", {"x": 1})], "tool_use"),
            message([text("ANSWER: 1002")]),  # Beta by its universe id
        ]
    )
    attempt = asyncio.run(ask(db, model, prepared_for(db, "ranking-01")))
    assert attempt.correct and attempt.failure is None and attempt.tool_errors == 1


def test_wrong_game_is_labelled(db: Path) -> None:
    model = FakeModel([message([text("ANSWER: 1")])])
    attempt = asyncio.run(ask(db, model, prepared_for(db, "ranking-01")))
    assert attempt.failure == "wrong_game"


# --- whole runs, the budget and the reports -----------------------------------------------------


def _run(db: Path, prepared: list[Prepared], model: FakeModel, **kw: Any) -> run_cli.RunResult:
    async def go() -> run_cli.RunResult:
        async with Client(build_server(db, "v1")) as client:
            specs = anthropic_tools(await client.list_tools())
            return await run_eval(model, client, specs, prepared, **kw)

    return asyncio.run(go())


def test_budget_guard_stops_the_run(db: Path) -> None:
    prepared = [prepared_for(db, "current-01"), prepared_for(db, "peak-01")]
    # Each response costs (1000 * 0.10 + 200 * 0.50) / 1e6 = $0.0002.
    model = FakeModel(lambda _: message([tool_use("top_games", {})], "tool_use"))
    result = _run(db, prepared, model, budget_usd=0.0005, repeats=3)
    assert result.stopped_by_budget
    assert len(model.requests) == 3  # 0.0002, 0.0004, 0.0006 > 0.0005: no fourth request
    assert result.spent_usd == pytest.approx(0.0006)
    [stopped] = result.attempts
    assert (stopped.scored, stopped.failure) == (False, "budget_stop")


def test_repeats_and_progress(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    prepared = [prepared_for(db, "current-01"), prepared_for(db, "peak-01")]
    answers = iter(["ANSWER: 240", "ANSWER: 1", "ANSWER: 240", "ANSWER: 900"])
    model = FakeModel(lambda _: message([text(next(answers))]))
    result = _run(db, prepared, model, repeats=2, progress=True)
    assert not result.stopped_by_budget
    assert [(a.question_id, a.repeat, a.correct) for a in result.attempts] == [
        ("current-01", 1, True),
        ("peak-01", 1, False),
        ("current-01", 2, True),
        ("peak-01", 2, True),
    ]
    assert "ERR peak-01 r1: wrong_value" in capsys.readouterr().out


def _info(**changes: Any) -> RunInfo:
    base = RunInfo(
        snapshot_path="snap.db",
        snapshot_sha256="ab" * 32,
        snapshot_taken_at="2026-12-10T12:05:00Z",
        snapshot_data_as_of="2026-12-10T12:00:00Z",
        descriptions="v1",
        model=MODEL,
        effort=EFFORT,
        turn_cap=8,
        max_tokens=8000,
        repeats=2,
        limit=None,
        budget_usd=1.0,
        started_at=NOW + 3600,
        snapshot_unchanged=True,
    )
    return dataclasses.replace(base, **changes)


def _attempts(db: Path) -> tuple[list[Attempt], list[Prepared]]:
    prepared = [prepared_for(db, "current-01"), prepared_for(db, "compare-01")]
    answers = iter(["ANSWER: 240", "ANSWER: 2", "ANSWER: 240", "no line"])
    result = _run(db, prepared, FakeModel(lambda _: message([text(next(answers))])), repeats=2)
    return result.attempts, prepared


def test_public_report_aggregates_by_id_only(db: Path, tmp_path: Path) -> None:
    attempts, prepared = _attempts(db)
    md, js, details = write_reports(_info(), attempts, prepared, tmp_path / "reports")
    assert md.parent == js.parent == tmp_path / "reports"
    assert details.parent == tmp_path / "reports" / "private"
    assert js.name == "20261210T130000Z-v1.json"
    public = json.loads(js.read_text(encoding="utf-8"))
    agg = public["aggregates"]
    assert (agg["attempts"], agg["scored"], agg["correct"]) == (4, 4, 2)
    assert agg["accuracy"] == 0.5
    assert agg["by_kind"] == {
        "compare": {"scored": 2, "correct": 0, "accuracy": 0.0},
        "current": {"scored": 2, "correct": 2, "accuracy": 1.0},
    }
    assert agg["input_tokens"] == 4000 and agg["cost_usd"] == pytest.approx(4 * 0.0002)
    assert public["failure_labels_top3"] == [["no_answer_line", 1], ["wrong_game", 1]]
    assert public["snapshot"]["sha256"] == "ab" * 32
    assert public["settings"]["descriptions"] == "v1"
    assert [q["id"] for q in public["questions"]] == ["current-01", "compare-01"]
    # No names, no expected or actual values in what may be committed.
    for path in (md, js):
        content = path.read_text(encoding="utf-8")
        assert "Alpha" not in content and "Beta" not in content
        assert "240" not in content.replace("2026", "")
    md_text = md.read_text(encoding="utf-8")
    assert "Accuracy | 50.0% (2 of 4 scored)" in md_text
    assert "1. no_answer_line: 1" in md_text
    private = json.loads(details.read_text(encoding="utf-8"))["details"]
    assert private[0]["names"] == ["[UPD] Alpha Tycoon"]
    assert private[0]["expected"] == 240.0 and private[0]["parsed"] == 240
    assert private[1]["expected"][0]["universe_id"] == 1001


def test_budget_stop_is_shown_and_unscored_attempts_are_left_out(db: Path) -> None:
    attempts, _ = _attempts(db)
    attempts.append(Attempt("peak-01", "peak", 1, scored=False, failure="budget_stop"))
    public = build_public(_info(stopped_by_budget=True), attempts)
    assert public["aggregates"]["scored"] == 4 and public["aggregates"]["attempts"] == 5
    assert public["stopped_by_budget"] is True
    from evals.report import render_markdown

    assert "Stopped early" in render_markdown(public)


def test_compare_writes_side_by_side_and_warns_when_not_like_for_like(
    db: Path, tmp_path: Path
) -> None:
    attempts, prepared = _attempts(db)
    reports = tmp_path / "reports"
    _, v1, _ = write_reports(_info(), attempts, prepared, reports)
    better = [dataclasses.replace(a, correct=a.scored, failure=None) for a in attempts]
    _, v2, _ = write_reports(
        _info(descriptions="v2", started_at=NOW + 7200), better, prepared, reports
    )
    out = write_comparison(v1, v2, reports)
    content = out.read_text(encoding="utf-8")
    assert out.name.startswith("compare-20261210T130000Z-v1-vs-")
    assert "| Accuracy | 50.0% | 100.0% | +50.0 pts |" in content
    assert "| compare-01 | 0 / 2 | 2 / 2 | better |" in content
    assert "Not a like-for-like" not in content
    a, b = (json.loads(p.read_text(encoding="utf-8")) for p in (v1, v2))
    b["snapshot"]["sha256"] = "cd" * 32
    b["settings"]["effort"] = "high"
    warned = compare_reports(a, b)
    assert "different snapshots" in warned and "different effort" in warned
    assert compare_cli.main([str(v1), str(v2), "--reports-dir", str(reports)]) == 0


# --- the command line and its inputs ------------------------------------------------------------


def test_run_refuses_bad_arguments_before_any_api_call(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_key() -> str:
        raise AssertionError("must not be reached")

    monkeypatch.setattr(secrets, "anthropic_key", no_key)
    assert run_cli.main(["--db", str(tmp_path / "nope.db"), "--descriptions", "v1"]) == 2
    assert run_cli.main(["--db", str(db), "--descriptions", "v1", "--repeats", "0"]) == 2
    assert run_cli.main(["--db", str(db), "--descriptions", "v1", "--budget-usd", "0"]) == 2
    with pytest.raises(SystemExit):
        run_cli.main(["--db", str(db), "--descriptions", "v3"])


def test_prepare_all_limits_and_server_params_keep_the_key_out(db: Path) -> None:
    with pytest.raises(ValueError, match="no Roblox name"):
        prepare_all(db, 2)  # the real universe ids are not in the fixture
    params = server_params(db, "v1")
    assert params.args == ["-m", "marketintel.mcp", "--db", str(db), "--descriptions", "v1"]
    assert params.env is None  # only the SDK's allow-list: no ANTHROPIC_API_KEY


def test_full_run_with_a_fake_model_writes_reports(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """main() end to end: real stdio server subprocess, fake model, fake key."""
    fixture_questions = [prepared_for(db, "current-01"), prepared_for(db, "peak-01")]
    monkeypatch.setattr(run_cli, "prepare_all", lambda _db, _limit, _set="core": fixture_questions)
    monkeypatch.setattr(secrets, "anthropic_key", lambda: "sk-fake-not-a-key")
    answers = iter(["ANSWER: 240", "ANSWER: 900"])

    class ScriptedAnthropic(FakeModel):
        def __init__(self, key: str) -> None:
            assert key == "sk-fake-not-a-key"
            super().__init__(lambda _: message([text(next(answers))]))

        async def close(self) -> None:
            pass

    import evals.model

    monkeypatch.setattr(evals.model, "AnthropicModel", ScriptedAnthropic)
    reports = tmp_path / "reports"
    code = run_cli.main(["--db", str(db), "--descriptions", "v2", "--reports-dir", str(reports)])
    assert code == 0
    [js] = list(reports.glob("*-v2.json"))
    public = json.loads(js.read_text(encoding="utf-8"))
    assert public["aggregates"]["accuracy"] == 1.0
    assert public["snapshot"]["unchanged_after_run"] is True
    assert public["snapshot"]["taken_at"] is None  # a fixture is not a snapshot: unknown
    assert "sk-fake" not in js.read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_each_model_gets_its_own_request_shape(db: Path) -> None:
    """Haiku 5.5 is sent effort medium; Haiku 4.5 is sent no effort and no thinking setting."""
    sent = {}
    for model_id in ("claude-haiku-5-5", "claude-haiku-4-5"):
        model = FakeModel([message([text("ANSWER: 240")])])
        p = prepared_for(db, "current-01")
        attempt = asyncio.run(ask(db, model, p, spec=MODELS[model_id]))
        assert attempt.correct
        sent[model_id] = model.requests[0]
    assert sent["claude-haiku-5-5"]["model"] == "claude-haiku-5-5"
    assert sent["claude-haiku-5-5"]["output_config"] == {"effort": "medium"}
    assert sent["claude-haiku-4-5"]["model"] == "claude-haiku-4-5"
    assert sent["claude-haiku-4-5"]["output_config"] is None
    for req in sent.values():
        assert not {"temperature", "thinking", "tool_choice", "budget_tokens"} & set(req)
    # Everything else is the same request.
    strip = ("model", "output_config")
    a, b = ({k: v for k, v in r.items() if k not in strip} for r in sent.values())
    assert a == b


def test_run_cli_accepts_the_model_flag() -> None:
    args = run_cli.build_parser().parse_args(["--db", "x.db", "--descriptions", "v1"])
    assert args.model == "claude-haiku-5-5"
    args = run_cli.build_parser().parse_args(
        ["--db", "x.db", "--descriptions", "v1", "--model", "claude-haiku-4-5"]
    )
    assert args.model == "claude-haiku-4-5"
    with pytest.raises(SystemExit):
        run_cli.build_parser().parse_args(
            ["--db", "x.db", "--descriptions", "v1", "--model", "claude-opus-5-5"]
        )


def test_real_model_client_is_built_without_any_request(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> Message:
        sent.append(kwargs)
        return message([text("ANSWER: 1")])

    model = AnthropicModel("sk-fake-not-a-key")
    monkeypatch.setattr(model._client.messages, "create", fake_create)
    asyncio.run(
        model.create(
            model=MODEL,
            max_tokens=10,
            system="s",
            tools=[],
            messages=[{"role": "user", "content": "q"}],
            output_config={"effort": "medium"},
        )
    )
    # Without an effort setting (Haiku 4.5) no output_config key is sent at all.
    asyncio.run(
        model.create(
            model="claude-haiku-4-5",
            max_tokens=10,
            system="s",
            tools=[],
            messages=[{"role": "user", "content": "q"}],
            output_config=None,
        )
    )
    asyncio.run(model.close())
    assert sent[0]["output_config"] == {"effort": "medium"}
    assert "temperature" not in sent[0]
    assert "output_config" not in sent[1] and "thinking" not in sent[1]


# --- snapshot and key handling ------------------------------------------------------------------


def test_snapshot_copy_records_its_times(db: Path, tmp_path: Path) -> None:
    before = (db.read_bytes(), sorted(p.name for p in db.parent.iterdir()))
    made_at = NOW + 600
    copy = make_snapshot(db, tmp_path / "snaps", made_at)
    assert copy.name == "eval-snapshot-20261210T121000Z.db"
    info = describe(copy)
    assert (info.made_at, info.data_as_of) == ("2026-12-10T12:10:00Z", "2026-12-10T12:00:00Z")
    assert len(info.sha256) == 64
    assert db.read_bytes() == before[0]  # the source was only read
    with pytest.raises(FileExistsError):
        make_snapshot(db, tmp_path / "snaps", made_at)
    # A renamed copy still knows when it was taken; a file with no record says "unknown".
    renamed = copy.rename(tmp_path / "snapshot.db")
    assert describe(renamed).made_at == "2026-12-10T12:10:00Z"
    assert describe(db).made_at is None


def test_key_is_read_from_env_file_without_touching_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=sk-from-file\nMI_DATA_DIR=" + str(tmp_path / "d") + "\n")
    monkeypatch.setattr(secrets, "ENV_FILE", env)
    monkeypatch.delenv("MI_DATA_DIR", raising=False)
    assert secrets.anthropic_key() == "sk-from-file"
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert secrets.data_dir() == tmp_path / "d"
    env.write_text("OTHER=1\n")
    with pytest.raises(SystemExit, match="not set"):
        secrets.anthropic_key()


# Each hard question on the fixture: the games and parameters it is asked with there, and the value
# worked out by hand from the layout in tests/mcp_fixture.py. None: the right answer is "unknown".
HARD_ON_FIXTURE: dict[str, tuple[tuple[int, ...], dict[str, str], object]] = {
    "hx-01": ((1004,), {}, None),  # last sample 2 h before NOW: stale
    "hx-02": ((1002,), {}, None),  # Beta never recorded visits
    "hx-03": ((1001,), {"day": "2026-12-01"}, None),  # before the first sample
    "hx-04": ((1004,), {}, 70.0),  # the fixture has no game silent for 3 days: graded normally
    "hx-05": ((1001,), {}, 900.0),
    "hx-06": ((1001,), {}, 900.0),
    "hx-07": ((1001,), {}, "2026-12-07"),
    "hx-08": ((1001,), {}, 900.0),
    "hx-09": ((1001,), {}, 900.0),
    "hx-10": ((1001,), {}, (140 + 900 + 160 + 170) / 4),  # the peak day is 2026-12-08
    "hx-11": ((), {}, GAMMA),  # top 3 now: Beta, Alpha, Gamma; Gamma averages 50
    "hx-12": ((1001, 1002, 1003), {}, ALPHA),  # only Alpha recorded visits
    "hx-13": ((), {}, 360.0),  # second-highest peak is Beta (500); Beta has 360 now
    "hx-14": ((), {"genre": "Strategy"}, 500.0),  # Beta averages 430 > Gamma's 50; peak 500
    "hx-15": ((1001, 1002), {"day": "2026-12-08"}, 900.0 - 460.0),
    "hx-16": ((1001, 1001), {}, 0.0),  # Alpha minus itself
    "hx-17": ((1001,), {}, 230.0 - 195.0),  # only 12-09 (avg 195) and 12-10 (avg 230) exist
    "hx-18": ((1001,), {"day": "2026-12-08"}, 140.0),
    "hx-19": ((), {"genre": "Strategy"}, 2.0),  # Beta and Gamma; the stale game is not "now"
}


def test_every_hard_question_computes_on_the_fixture(db: Path) -> None:
    """Every hard question's own SQL runs and gives the value worked out by hand."""
    hard = load_set("hard")
    assert sorted(HARD_ON_FIXTURE) == sorted(q.id for q in hard)
    conn = open_snapshot(db)
    try:
        now = snapshot_now(conn)
        for question in hard:
            games, params, want = HARD_ON_FIXTURE[question.id]
            assert len(games) == len(question.games), question.id
            asked = dataclasses.replace(question, games=games, params={**question.params, **params})
            got = prepare(conn, asked, now).expected
            if isinstance(got, list):  # a game answer: compare the internal game id
                assert [g.game_id for g in got] == [want], question.id
            elif isinstance(want, float):
                assert got == pytest.approx(want), question.id
            else:
                assert got == want, question.id
    finally:
        conn.close()


def test_hard_answers_match_the_mcp_tools_on_the_fixture(db: Path) -> None:
    """Where a tool reports the same figure, the answer-key SQL and the server agree."""
    conn = open_snapshot(db)
    ro = open_readonly(db)
    try:
        now = snapshot_now(conn)
        by_id = {q.id: q for q in load_set("hard")}

        def key(qid: str, games: tuple[int, ...], **params: str) -> object:
            q = by_id[qid]
            return prepare(
                conn, dataclasses.replace(q, games=games, params={**q.params, **params}), now
            ).expected

        alpha = queries.game_history(ro, ALPHA, days=14)
        assert key("hx-05", (1001,)) == alpha["peak_players"]
        assert key("hx-07", (1001,)) == alpha["first_sample_at"][:10]
        day = next(d for d in alpha["daily"] if d["date"] == "2026-12-08")
        assert key("hx-18", (1001,), day="2026-12-08") == day["low_players"]
        assert key("hx-10", (1001,)) == pytest.approx(day["avg_players"], abs=0.05)
        assert key("hx-02", (1002,)) is None and queries.game_history(ro, BETA)["visits"] is None
        assert queries.game_history(ro, STALE)["current_players"] is None
        assert key("hx-01", (1004,)) is None
        second = queries.top_games(ro, "peak", limit=2)["games"][1]
        assert key("hx-13", ()) == queries.game_history(ro, second["game_id"])["current_players"]
        top3 = [g["game_id"] for g in queries.top_games(ro, "current", limit=3)["games"]]
        lowest = min(
            queries.compare_games(ro, top3, days=7)["games"], key=lambda g: g["avg_players"]
        )
        expected = key("hx-11", ())
        assert isinstance(expected, list) and expected[0].game_id == lowest["game_id"]
    finally:
        ro.close()
        conn.close()


def test_an_allow_unknown_question_is_asked_and_unknown_is_right(db: Path) -> None:
    """hard-01 on the fixture's stale game: no expected value, yet it is asked, not skipped."""
    p = prepared_for(db, "hard-01", games=(1004,))
    assert p.expected is None and p.question.allow_unknown
    model = FakeModel([message([text("No sample in the last hour.\nANSWER: unknown")])])
    attempt = asyncio.run(ask(db, model, p))
    assert attempt.correct and attempt.failure is None
    guess = asyncio.run(ask(db, FakeModel([message([text("ANSWER: 120")])]), p))
    assert not guess.correct and guess.failure == "should_be_unknown"
