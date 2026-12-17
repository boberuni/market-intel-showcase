"""Run the evaluation: every question, one model, one version of the tool descriptions.

Usage (from the project folder)::

    py -m uv run python -m evals.run --db <snapshot.db> --descriptions v1|v2 [--limit 2] [--repeats N]
        [--budget-usd 1.0]

How it works
------------
1. Fingerprint the snapshot (sha256) and read its times (``evals.snapshot.describe``).
2. Open it read-only, fill in the questions' names and compute the answer key
   (``evals.questions``). This happens before any API call, so a broken question costs nothing.
3. Start the MCP server as a subprocess over stdio: ``python -m marketintel.mcp --db <snapshot>
   --descriptions <v>``. The SDK gives the child only an allow-list of environment variables,
   which does not include ``ANTHROPIC_API_KEY``; nothing here adds it.
4. Ask each question (``evals.harness``), ``--repeats`` times, until done or until the
   accumulated cost passes ``--budget-usd``.
5. Check the snapshot's sha256 again (it must be unchanged) and write the reports
   (``evals.report``).

The key comes only from ``evals.secrets.anthropic_key()`` and is handed to the API client.
It is never printed, logged or written to a report.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters

from evals.harness import (
    MAX_TOKENS,
    TURN_CAP,
    Attempt,
    Budget,
    BudgetExceeded,
    ToolCaller,
    anthropic_tools,
    run_question,
)
from evals.model import DEFAULT_SPEC, MODEL, MODELS, ModelClient, ModelSpec
from evals.questions import QUESTION_SETS, Prepared, load_set, open_snapshot, prepare, snapshot_now
from evals.report import REPORTS_DIR, RunInfo, write_reports
from evals.snapshot import describe
from marketintel.config import PROJECT_ROOT
from marketintel.mcp.descriptions import DESCRIPTIONS
from marketintel.timeutil import SystemClock

DEFAULT_BUDGET_USD = 1.0  # the owner's cap for everything; a single run should stay well under


@dataclass
class RunResult:
    attempts: list[Attempt]
    stopped_by_budget: bool
    spent_usd: float


def prepare_all(db: Path, limit: int | None, question_set: str = "core") -> list[Prepared]:
    questions = load_set(question_set)
    if limit is not None:
        questions = questions[:limit]
    conn = open_snapshot(db)
    try:
        now = snapshot_now(conn)
        return [prepare(conn, q, now) for q in questions]
    finally:
        conn.close()


async def run_eval(
    model: ModelClient,
    tools: ToolCaller,
    tool_specs: list[dict[str, Any]],
    prepared: list[Prepared],
    *,
    repeats: int = 1,
    budget_usd: float = DEFAULT_BUDGET_USD,
    turn_cap: int = TURN_CAP,
    max_tokens: int = MAX_TOKENS,
    progress: bool = False,
    spec: ModelSpec = DEFAULT_SPEC,
) -> RunResult:
    """Ask every prepared question ``repeats`` times; stop when the budget is passed."""
    budget = Budget(budget_usd)
    attempts: list[Attempt] = []
    for repeat in range(1, repeats + 1):
        for p in prepared:
            attempt: Attempt | None = None
            try:
                attempt = await run_question(
                    model,
                    tools,
                    tool_specs,
                    p,
                    budget,
                    repeat=repeat,
                    turn_cap=turn_cap,
                    max_tokens=max_tokens,
                    spec=spec,
                )
            except BudgetExceeded:
                # The attempt in progress was not finished: keep it on record, unscored.
                attempts.append(
                    Attempt(
                        p.question.id, p.question.kind, repeat, scored=False, failure="budget_stop"
                    )
                )
                return RunResult(attempts, True, budget.spent_usd)
            attempts.append(attempt)
            if progress:
                mark = "ok " if attempt.correct else "ERR"
                print(
                    f"{mark} {attempt.question_id} r{repeat}: {attempt.failure or 'correct'}"
                    f" ({attempt.tool_calls} calls, ${budget.spent_usd:.4f} so far)",
                    flush=True,
                )
    return RunResult(attempts, False, budget.spent_usd)


def server_params(db: Path, descriptions: str) -> StdioServerParameters:
    # No env= on purpose: the SDK's default child environment is an allow-list without the key.
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "marketintel.mcp", "--db", str(db), "--descriptions", descriptions],
        cwd=str(PROJECT_ROOT),
    )


async def _main_async(args: argparse.Namespace) -> int:
    from evals.model import AnthropicModel
    from evals.secrets import anthropic_key

    db: Path = args.db.resolve()
    spec = MODELS[args.model]
    info = describe(db)
    prepared = prepare_all(db, args.limit, args.questions)
    # A question whose SQL finds nothing is not asked, unless "unknown" is its right answer.
    unanswerable = [
        p.question.id for p in prepared if p.expected is None and not p.question.allow_unknown
    ]
    if unanswerable:
        print(f"warning: the snapshot cannot answer {', '.join(unanswerable)} (not asked)")
    started_at = SystemClock().now()
    model = AnthropicModel(anthropic_key())
    try:
        async with Client(server_params(db, args.descriptions)) as client:
            specs = anthropic_tools(await client.list_tools())
            result = await run_eval(
                model,
                client,
                specs,
                prepared,
                repeats=args.repeats,
                budget_usd=args.budget_usd,
                turn_cap=args.turn_cap,
                max_tokens=args.max_tokens,
                progress=True,
                spec=spec,
            )
    finally:
        await model.close()
    after = describe(db)
    run_info = RunInfo(
        snapshot_path=db.name,  # the name only: a full path can hold the Windows user name
        snapshot_sha256=info.sha256,
        snapshot_taken_at=info.made_at,
        snapshot_data_as_of=info.data_as_of,
        descriptions=args.descriptions,
        question_set=args.questions,
        model=spec.id,
        effort=spec.effort or "none",  # "none": the model takes no effort setting
        turn_cap=args.turn_cap,
        max_tokens=args.max_tokens,
        repeats=args.repeats,
        limit=args.limit,
        budget_usd=args.budget_usd,
        started_at=started_at,
    )
    run_info = replace(
        run_info,
        stopped_by_budget=result.stopped_by_budget,
        snapshot_unchanged=after.sha256 == info.sha256,
    )
    md, js, details = write_reports(run_info, result.attempts, prepared, args.reports_dir)
    if result.stopped_by_budget:
        print(f"stopped: the budget of ${args.budget_usd:.2f} was passed")
    print(f"spent: ${result.spent_usd:.4f}")
    print(f"report: {md}\nreport: {js}\nprivate details: {details}")
    return 1 if result.stopped_by_budget else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__.split("\n")[0])
    parser.add_argument("--db", required=True, type=Path, help="the frozen snapshot to read")
    parser.add_argument("--descriptions", required=True, choices=sorted(DESCRIPTIONS))
    parser.add_argument(
        "--questions",
        choices=sorted(QUESTION_SETS),
        default="core",
        help="core (the measured 34), hard (19 harder questions) or all",
    )
    parser.add_argument(
        "--model",
        choices=sorted(MODELS),
        default=MODEL,
        help="claude-haiku-5-5 (default, effort medium) or claude-haiku-4-5 (no effort, thinking off)",
    )
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    parser.add_argument("--repeats", type=int, default=1, help="ask each question N times")
    parser.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD)
    parser.add_argument("--turn-cap", type=int, default=TURN_CAP)
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.db.is_file():
        print(f"snapshot not found: {args.db}", file=sys.stderr)
        return 2
    if args.repeats < 1 or (args.limit is not None and args.limit < 1) or args.budget_usd <= 0:
        print("--repeats and --limit must be at least 1, --budget-usd above 0", file=sys.stderr)
        return 2
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
