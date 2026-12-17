"""The agent loop: one question, a model, the MCP tools, and a record of everything that happened.

How it works
------------
A *manual* tool loop, so every request and every tool call can be timed and logged:

1. Send the question with the harness's system prompt and the server's tool list.
2. Check ``stop_reason`` **before** reading the content: ``refusal``, ``max_tokens`` and a full
   context window end the attempt with that failure label.
3. Append the response's content to the conversation **unchanged**, as the assistant turn.
   Haiku 5.5 thinks by default and returns thinking blocks; the API needs them back exactly as
   they were sent, so they are never edited or dropped.
4. Run every ``tool_use`` block through the MCP client and send all ``tool_result`` blocks back
   in **one** user message (``is_error: true`` for a failed call, so the model can correct it).
5. Stop on ``end_turn`` and grade the final text. After ``turn_cap`` requests without a final
   answer the attempt fails as ``turn_cap``.

The model is any :class:`evals.model.ModelClient` and the tools are anything with
``call_tool(name, args)`` (an MCP ``Client``), so tests run the very same loop with a fake
model and an in-process server.

**Budget.** :class:`Budget` adds up the cost of every response. Before each request it checks
the total; once the total has passed the limit the run stops (:class:`BudgetExceeded`), and the
question in progress is recorded as ``budget_stop`` and left out of the accuracy.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from mcp.types import CallToolResult, TextContent

from evals.grading import grade
from evals.model import DEFAULT_SPEC, ModelClient, ModelSpec, TokenCount, cost_usd
from evals.questions import Prepared

TURN_CAP = 8  # model requests per question
MAX_TOKENS = 8000  # per response; thinking counts towards it

# Identical for v1 and v2: only the tool descriptions may differ between the two runs.
SYSTEM_PROMPT = """\
You answer questions about Roblox games using the market-intel tools, which read a database of \
player counts sampled by Market Intel. Use the tools; do not answer from memory.

End your reply with exactly one line in this form:
ANSWER: <value>
- a number: plain digits, no commas, no units (for example 12345 or 123.4)
- a game: its game_id (for example 42)
- several games: their game_ids separated by commas, in the order asked (for example 42,7,19)
- a date: YYYY-MM-DD
If the data cannot answer the question, write: ANSWER: unknown"""

ANSWER_HINTS = {
    "number": "Answer with a number.",
    "game": "Answer with one game_id.",
    "games": "Answer with the game_ids, comma-separated, in order.",
    "date": "Answer with a date (YYYY-MM-DD).",
}


class ToolCaller(Protocol):
    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> CallToolResult: ...


class BudgetExceeded(RuntimeError):
    """The accumulated cost has passed the run's limit."""


@dataclass
class Budget:
    limit_usd: float
    spent_usd: float = 0.0

    def check(self) -> None:
        if self.spent_usd > self.limit_usd:
            raise BudgetExceeded(
                f"spent ${self.spent_usd:.4f}, over the ${self.limit_usd:.2f} limit"
            )

    def add(self, dollars: float) -> None:
        self.spent_usd += dollars


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    is_error: bool
    seconds: float
    result_chars: int
    error_text: str | None = None  # the message the model saw when the call failed


@dataclass
class Attempt:
    """Everything about one question asked once."""

    question_id: str
    kind: str
    repeat: int
    scored: bool = True  # False: left out of the accuracy (budget stop, no expected answer)
    correct: bool = False
    failure: str | None = None
    turns: int = 0
    seconds: float = 0.0
    tokens: TokenCount = field(default_factory=TokenCount)
    cost_usd: float = 0.0
    stop_reason: str | None = None
    final_text: str = ""
    answer_text: str | None = None
    parsed: Any = None
    calls: list[ToolCall] = field(default_factory=list)

    @property
    def tool_calls(self) -> int:
        return len(self.calls)

    @property
    def tool_errors(self) -> int:
        return sum(1 for c in self.calls if c.is_error)


def anthropic_tools(listing: Any) -> list[dict[str, Any]]:
    """MCP ``list_tools()`` result -> the Messages API ``tools`` parameter."""
    return [
        {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
        for t in listing.tools
    ]


def _result_text(result: CallToolResult) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


async def _run_tool(tools: ToolCaller, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    try:
        result = await tools.call_tool(name, arguments)
    except Exception as exc:  # an unknown tool name, a broken pipe: tell the model, keep going
        return f"tool call failed: {exc}", True
    return _result_text(result), bool(result.is_error)


def _final_failure(attempt: Attempt, grade_failure: str | None) -> str | None:
    """One label per failed attempt. A format problem wins over a tool error, which wins over
    a plain wrong value: the earlier cause is the more useful thing to fix first."""
    if grade_failure is None:
        return None
    if grade_failure in ("no_answer_line", "unparseable_answer", "answered_unknown"):
        return grade_failure
    if attempt.tool_errors:
        return "tool_error"
    return grade_failure


async def run_question(
    model: ModelClient,
    tools: ToolCaller,
    tool_specs: list[dict[str, Any]],
    prepared: Prepared,
    budget: Budget,
    *,
    repeat: int = 1,
    turn_cap: int = TURN_CAP,
    max_tokens: int = MAX_TOKENS,
    spec: ModelSpec = DEFAULT_SPEC,
) -> Attempt:
    """Ask one question and record the attempt. Raises :class:`BudgetExceeded` only after the
    attempt in progress has been marked; the caller stops the run."""
    q = prepared.question
    attempt = Attempt(q.id, q.kind, repeat)
    if prepared.expected is None and not prepared.question.allow_unknown:
        # The snapshot cannot answer it: do not spend money asking.
        attempt.scored, attempt.failure = False, "no_expected"
        return attempt
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": f"{prepared.text}\n\n{ANSWER_HINTS[q.answer]}"}
    ]
    started = time.perf_counter()  # a duration, not a wall-clock time
    try:
        await _loop(model, tools, tool_specs, messages, attempt, budget, turn_cap, max_tokens, spec)
    finally:
        attempt.seconds = time.perf_counter() - started
    if attempt.failure is None:
        result = grade(prepared, attempt.final_text)
        attempt.correct = result.correct
        attempt.answer_text, attempt.parsed = result.answer_text, result.parsed
        attempt.failure = _final_failure(attempt, result.failure)
    return attempt


async def _loop(
    model: ModelClient,
    tools: ToolCaller,
    tool_specs: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    attempt: Attempt,
    budget: Budget,
    turn_cap: int,
    max_tokens: int,
    spec: ModelSpec,
) -> None:
    for _ in range(turn_cap):
        try:
            budget.check()
        except BudgetExceeded:
            attempt.scored, attempt.failure = False, "budget_stop"
            raise
        response = await model.create(
            model=spec.id,
            max_tokens=max_tokens,
            system=SYSTEM_PROMPT,
            tools=tool_specs,
            messages=messages,
            output_config=spec.output_config(),
        )
        attempt.turns += 1
        used = TokenCount.from_usage(response.usage)
        attempt.tokens = attempt.tokens + used
        dollars = cost_usd(used, spec)
        attempt.cost_usd += dollars
        budget.add(dollars)
        attempt.stop_reason = response.stop_reason
        # Checked before the content is read: these responses are incomplete or empty.
        if response.stop_reason in ("refusal", "max_tokens", "model_context_window_exceeded"):
            attempt.failure = str(response.stop_reason)
            return
        messages.append({"role": "assistant", "content": response.content})
        uses = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason == "tool_use" and uses:
            results = []
            for block in uses:
                arguments = dict(block.input) if isinstance(block.input, dict) else {}
                t0 = time.perf_counter()
                text, is_error = await _run_tool(tools, block.name, arguments)
                attempt.calls.append(
                    ToolCall(
                        block.name,
                        arguments,
                        is_error,
                        time.perf_counter() - t0,
                        len(text),
                        text if is_error else None,
                    )
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": text,
                        "is_error": is_error,
                    }
                )
            messages.append({"role": "user", "content": results})  # all results in one turn
            continue
        if response.stop_reason == "pause_turn":
            continue  # the API asks us to send the conversation back as it is
        attempt.final_text = "\n".join(b.text for b in response.content if b.type == "text")
        return
    attempt.failure = "turn_cap"
