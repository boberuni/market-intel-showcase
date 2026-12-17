"""Scoring with pandas, and the report files.

How it works
------------
* :func:`frame` turns the attempts into one pandas row each. Everything else is computed from
  that table, so the Markdown, the JSON and the comparison all agree.
* **Accuracy** counts only *scored* attempts: an attempt stopped by the budget, or a question the
  snapshot cannot answer, is listed but not counted as right or wrong.
* Two places, on purpose:

  - ``evals/reports/<stamp>-<version>.md`` and ``.json``: safe to commit. Questions appear **by
    id only**; no game names, no expected or actual values.
  - ``evals/reports/private/<stamp>-<version>-details.json``: the question text with names, the
    expected and actual values, the final text and every tool call. ``private/`` is in
    ``.gitignore``.

* :func:`compare_reports` reads two public JSON reports (v1 and v2) and writes them side by side.
  It warns when they were not run on the same snapshot, model or effort, because then the
  difference is not only the descriptions.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from evals.harness import Attempt
from evals.questions import GameIds, Prepared
from marketintel.timeutil import to_iso

REPORTS_DIR = Path(__file__).with_name("reports")


@dataclass(frozen=True)
class RunInfo:
    """What a report needs to say about how the run was made."""

    snapshot_path: str
    snapshot_sha256: str
    snapshot_taken_at: str | None
    snapshot_data_as_of: str
    descriptions: str
    model: str
    effort: str
    turn_cap: int
    max_tokens: int
    repeats: int
    limit: int | None
    budget_usd: float
    started_at: int  # Unix seconds, UTC
    stopped_by_budget: bool = False
    snapshot_unchanged: bool | None = None  # sha256 after the run equals the one before
    question_set: str = "core"  # core, hard or all

    @property
    def run_id(self) -> str:
        stamp = to_iso(self.started_at).replace("-", "").replace(":", "")
        return f"{stamp}-{self.descriptions}"


COLUMNS = [
    "id",
    "kind",
    "repeat",
    "scored",
    "correct",
    "failure",
    "tool_calls",
    "tool_errors",
    "turns",
    "seconds",
    "input_tokens",
    "output_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "cost_usd",
    "stop_reason",
]


def frame(attempts: list[Attempt]) -> pd.DataFrame:
    """One row per attempt, by question id only."""
    rows = [
        {
            "id": a.question_id,
            "kind": a.kind,
            "repeat": a.repeat,
            "scored": a.scored,
            "correct": a.correct,
            "failure": a.failure,
            "tool_calls": a.tool_calls,
            "tool_errors": a.tool_errors,
            "turns": a.turns,
            "seconds": a.seconds,
            "input_tokens": a.tokens.input,
            "output_tokens": a.tokens.output,
            "cache_write_tokens": a.tokens.cache_write,
            "cache_read_tokens": a.tokens.cache_read,
            "cost_usd": a.cost_usd,
            "stop_reason": a.stop_reason,
        }
        for a in attempts
    ]
    return pd.DataFrame(rows, columns=COLUMNS)


def _ratio(part: int, whole: int) -> float | None:
    return None if whole == 0 else part / whole


def aggregates(df: pd.DataFrame) -> dict[str, Any]:
    scored = df[df["scored"]]
    correct = int(scored["correct"].sum())
    by_kind = {}
    for kind, group in scored.groupby("kind", sort=True):
        n, ok = len(group), int(group["correct"].sum())
        by_kind[str(kind)] = {"scored": n, "correct": ok, "accuracy": _ratio(ok, n)}
    return {
        "attempts": len(df),
        "scored": len(scored),
        "correct": correct,
        "accuracy": _ratio(correct, len(scored)),
        "by_kind": by_kind,
        "tool_calls_total": int(df["tool_calls"].sum()),
        "tool_calls_mean": float(df["tool_calls"].mean()) if len(df) else None,
        "tool_errors_total": int(df["tool_errors"].sum()),
        "seconds_total": float(df["seconds"].sum()),
        "seconds_mean": float(df["seconds"].mean()) if len(df) else None,
        "input_tokens": int(df["input_tokens"].sum()),
        "output_tokens": int(df["output_tokens"].sum()),
        "cache_write_tokens": int(df["cache_write_tokens"].sum()),
        "cache_read_tokens": int(df["cache_read_tokens"].sum()),
        "cost_usd": float(df["cost_usd"].sum()),
        "cost_usd_mean": float(df["cost_usd"].mean()) if len(df) else None,
    }


def failure_counts(df: pd.DataFrame) -> list[tuple[str, int]]:
    """Failure labels of scored attempts, most common first (ties by label, for stable output)."""
    failed = df[df["scored"] & ~df["correct"]]
    counts = failed["failure"].fillna("unlabelled").value_counts()
    return sorted(((str(k), int(v)) for k, v in counts.items()), key=lambda kv: (-kv[1], kv[0]))


def per_question(df: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for qid, group in df.groupby("id", sort=False):
        scored = group[group["scored"]]
        rows.append(
            {
                "id": str(qid),
                "kind": str(group["kind"].iloc[0]),
                "attempts": len(group),
                "correct": int(scored["correct"].sum()),
                "accuracy": _ratio(int(scored["correct"].sum()), len(scored)),
                "tool_calls_mean": float(group["tool_calls"].mean()),
                "seconds_mean": float(group["seconds"].mean()),
                "input_tokens": int(group["input_tokens"].sum()),
                "output_tokens": int(group["output_tokens"].sum()),
                "cost_usd": float(group["cost_usd"].sum()),
                "failures": sorted(str(f) for f in group["failure"].dropna()),
            }
        )
    return rows


def build_public(info: RunInfo, attempts: list[Attempt]) -> dict[str, Any]:
    df = frame(attempts)
    return {
        "run_id": info.run_id,
        "created_at": to_iso(info.started_at),
        "snapshot": {
            "path": info.snapshot_path,
            "sha256": info.snapshot_sha256,
            "taken_at": info.snapshot_taken_at,
            "data_as_of": info.snapshot_data_as_of,
            "unchanged_after_run": info.snapshot_unchanged,
        },
        "settings": {
            "model": info.model,
            "effort": info.effort,
            "descriptions": info.descriptions,
            "question_set": info.question_set,
            "turn_cap": info.turn_cap,
            "max_tokens": info.max_tokens,
            "repeats": info.repeats,
            "limit": info.limit,
            "budget_usd": info.budget_usd,
        },
        "stopped_by_budget": info.stopped_by_budget,
        "aggregates": aggregates(df),
        "failure_labels_top3": failure_counts(df)[:3],
        "questions": per_question(df),
    }


def _expected_json(value: float | str | list[GameIds] | None) -> Any:
    if isinstance(value, list):
        return [asdict(g) for g in value]
    return value


def build_private(
    info: RunInfo, attempts: list[Attempt], prepared: list[Prepared]
) -> dict[str, Any]:
    by_id = {p.question.id: p for p in prepared}
    details = []
    for a in attempts:
        p = by_id[a.question_id]
        details.append(
            {
                "id": a.question_id,
                "repeat": a.repeat,
                "question": p.text,
                "names": list(p.names),
                "expected": _expected_json(p.expected),
                "answer_text": a.answer_text,
                "parsed": a.parsed,
                "correct": a.correct,
                "failure": a.failure,
                "stop_reason": a.stop_reason,
                "final_text": a.final_text,
                "calls": [asdict(c) for c in a.calls],
            }
        )
    return {"run_id": info.run_id, "details": details}


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:,.{digits}f}"


def render_markdown(report: dict[str, Any]) -> str:
    agg, snap, cfg = report["aggregates"], report["snapshot"], report["settings"]
    lines = [
        f"# Eval report {report['run_id']}",
        "",
        f"- Created: {report['created_at']}",
        f"- Snapshot: `{snap['path']}`",
        f"- sha256: `{snap['sha256']}` (unchanged after the run: {snap['unchanged_after_run']})",
        f"- Snapshot taken at: {snap['taken_at'] or 'unknown'}; data as of: {snap['data_as_of']}",
        f"- Model: {cfg['model']}, effort {cfg['effort']}, descriptions **{cfg['descriptions']}**",
        f"- Turn cap {cfg['turn_cap']}, max tokens {cfg['max_tokens']}, repeats {cfg['repeats']},"
        f" limit {cfg['limit'] or 'all'}, budget ${cfg['budget_usd']:.2f},"
        f" questions: {cfg.get('question_set', 'core')}",
    ]
    if report["stopped_by_budget"]:
        lines.append("- **Stopped early: the budget was reached.** Later questions were not asked.")
    lines += [
        "",
        "## Totals",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Accuracy | {_pct(agg['accuracy'])} ({agg['correct']} of {agg['scored']} scored) |",
        f"| Attempts (incl. unscored) | {agg['attempts']} |",
        f"| Tool calls, mean per attempt | {_num(agg['tool_calls_mean'])} |",
        f"| Tool errors, total | {agg['tool_errors_total']} |",
        f"| Seconds, mean per attempt | {_num(agg['seconds_mean'])} |",
        f"| Input tokens | {agg['input_tokens']:,} |",
        f"| Output tokens | {agg['output_tokens']:,} |",
        f"| Cache write / read tokens | {agg['cache_write_tokens']:,} / {agg['cache_read_tokens']:,} |",
        f"| Cost, total | ${agg['cost_usd']:.4f} |",
        "",
        "## Accuracy by kind",
        "",
        "| Kind | Correct | Scored | Accuracy |",
        "|---|---|---|---|",
    ]
    for kind, k in agg["by_kind"].items():
        lines.append(f"| {kind} | {k['correct']} | {k['scored']} | {_pct(k['accuracy'])} |")
    lines += ["", "## Top failure labels", ""]
    if report["failure_labels_top3"]:
        lines += [
            f"{i}. {label}: {n}" for i, (label, n) in enumerate(report["failure_labels_top3"], 1)
        ]
    else:
        lines.append("None.")
    lines += [
        "",
        "## Per question (by id)",
        "",
        "| Id | Kind | Correct / attempts | Tool calls (mean) | Seconds (mean) | Cost | Failures |",
        "|---|---|---|---|---|---|---|",
    ]
    for q in report["questions"]:
        lines.append(
            f"| {q['id']} | {q['kind']} | {q['correct']} / {q['attempts']} |"
            f" {_num(q['tool_calls_mean'], 1)} | {_num(q['seconds_mean'], 1)} |"
            f" ${q['cost_usd']:.4f} | {', '.join(q['failures']) or '-'} |"
        )
    lines += [
        "",
        "Names, expected and actual values are in `private/` (not committed).",
        "",
    ]
    return "\n".join(lines)


def write_reports(
    info: RunInfo,
    attempts: list[Attempt],
    prepared: list[Prepared],
    reports_dir: Path = REPORTS_DIR,
) -> tuple[Path, Path, Path]:
    """Write the public .md and .json and the private details; returns the three paths."""
    public = build_public(info, attempts)
    private_dir = reports_dir / "private"
    private_dir.mkdir(parents=True, exist_ok=True)
    md = reports_dir / f"{info.run_id}.md"
    js = reports_dir / f"{info.run_id}.json"
    details = private_dir / f"{info.run_id}-details.json"
    md.write_text(render_markdown(public), encoding="utf-8")
    js.write_text(json.dumps(public, indent=2), encoding="utf-8")
    details.write_text(
        json.dumps(build_private(info, attempts, prepared), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return md, js, details


# --- comparison ---------------------------------------------------------------------------------


def _change(a: float | None, b: float | None, pct: bool = False) -> str:
    if a is None or b is None:
        return "-"
    diff = b - a
    return f"{diff * 100:+.1f} pts" if pct else f"{diff:+,.4g}"


def compare_reports(a: dict[str, Any], b: dict[str, Any]) -> str:
    """Markdown with two public reports side by side (normally v1 then v2)."""
    va, vb = a["settings"]["descriptions"], b["settings"]["descriptions"]
    warnings = []
    if a["snapshot"]["sha256"] != b["snapshot"]["sha256"]:
        warnings.append("different snapshots (sha256 differs)")
    for key in ("model", "effort", "turn_cap", "max_tokens", "repeats", "limit"):
        if a["settings"][key] != b["settings"][key]:
            warnings.append(f"different {key}: {a['settings'][key]} vs {b['settings'][key]}")
    if {q["id"] for q in a["questions"]} != {q["id"] for q in b["questions"]}:
        warnings.append("different question sets")
    for r in (a, b):
        if r["stopped_by_budget"]:
            warnings.append(f"{r['run_id']} was stopped by the budget")
    aa, ab = a["aggregates"], b["aggregates"]
    lines = [
        f"# Tool descriptions {va} vs {vb}",
        "",
        f"- {va}: `{a['run_id']}`",
        f"- {vb}: `{b['run_id']}`",
        f"- Snapshot sha256: `{a['snapshot']['sha256']}`, data as of {a['snapshot']['data_as_of']}",
        f"- Model: {a['settings']['model']}, effort {a['settings']['effort']}",
        "",
    ]
    if warnings:
        lines += ["**Not a like-for-like comparison:**", ""]
        lines += [f"- {w}" for w in warnings]
        lines.append("")
    lines += [
        f"| Measure | {va} | {vb} | Change |",
        "|---|---|---|---|",
        f"| Accuracy | {_pct(aa['accuracy'])} | {_pct(ab['accuracy'])} |"
        f" {_change(aa['accuracy'], ab['accuracy'], pct=True)} |",
        f"| Correct / scored | {aa['correct']} / {aa['scored']} | {ab['correct']} / {ab['scored']} | |",
        f"| Tool calls, mean | {_num(aa['tool_calls_mean'])} | {_num(ab['tool_calls_mean'])} |"
        f" {_change(aa['tool_calls_mean'], ab['tool_calls_mean'])} |",
        f"| Tool errors, total | {aa['tool_errors_total']} | {ab['tool_errors_total']} |"
        f" {_change(aa['tool_errors_total'], ab['tool_errors_total'])} |",
        f"| Seconds, mean | {_num(aa['seconds_mean'])} | {_num(ab['seconds_mean'])} |"
        f" {_change(aa['seconds_mean'], ab['seconds_mean'])} |",
        f"| Input tokens | {aa['input_tokens']:,} | {ab['input_tokens']:,} |"
        f" {_change(aa['input_tokens'], ab['input_tokens'])} |",
        f"| Output tokens | {aa['output_tokens']:,} | {ab['output_tokens']:,} |"
        f" {_change(aa['output_tokens'], ab['output_tokens'])} |",
        f"| Cost | ${aa['cost_usd']:.4f} | ${ab['cost_usd']:.4f} |"
        f" {_change(aa['cost_usd'], ab['cost_usd'])} |",
        "",
        "## Accuracy by kind",
        "",
        f"| Kind | {va} | {vb} |",
        "|---|---|---|",
    ]
    for kind in sorted(set(aa["by_kind"]) | set(ab["by_kind"])):
        ka, kb = aa["by_kind"].get(kind, {}), ab["by_kind"].get(kind, {})
        lines.append(f"| {kind} | {_pct(ka.get('accuracy'))} | {_pct(kb.get('accuracy'))} |")
    lines += ["", "## Top failure labels", "", f"| | {va} | {vb} |", "|---|---|---|"]
    fa, fb = a["failure_labels_top3"], b["failure_labels_top3"]
    for i in range(max(len(fa), len(fb), 1)):
        ca = f"{fa[i][0]} ({fa[i][1]})" if i < len(fa) else "-"
        cb = f"{fb[i][0]} ({fb[i][1]})" if i < len(fb) else "-"
        lines.append(f"| {i + 1} | {ca} | {cb} |")
    qa = {q["id"]: q for q in a["questions"]}
    qb = {q["id"]: q for q in b["questions"]}
    lines += [
        "",
        "## Per question (correct / attempts)",
        "",
        f"| Id | {va} | {vb} | |",
        "|---|---|---|---|",
    ]
    for qid in sorted(set(qa) | set(qb)):
        x, y = qa.get(qid), qb.get(qid)
        cx = f"{x['correct']} / {x['attempts']}" if x else "-"
        cy = f"{y['correct']} / {y['attempts']}" if y else "-"
        mark = ""
        if x and y and x["accuracy"] is not None and y["accuracy"] is not None:
            mark = (
                "better"
                if y["accuracy"] > x["accuracy"]
                else "worse"
                if y["accuracy"] < x["accuracy"]
                else ""
            )
        lines.append(f"| {qid} | {cx} | {cy} | {mark} |")
    lines.append("")
    return "\n".join(lines)


def write_comparison(a_path: Path, b_path: Path, reports_dir: Path = REPORTS_DIR) -> Path:
    a = json.loads(a_path.read_text(encoding="utf-8"))
    b = json.loads(b_path.read_text(encoding="utf-8"))
    out = reports_dir / f"compare-{a['run_id']}-vs-{b['run_id']}.md"
    reports_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(compare_reports(a, b), encoding="utf-8")
    return out
