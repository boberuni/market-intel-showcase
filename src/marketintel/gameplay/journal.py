"""The "Games to Watch" journal: calls made before the outcome is known, checked later.

How it works
------------
1. **A prediction** says whether a game will *grow*, *hold* or *fall* over 7, 14 or 28 days,
   with the reasoning in the owner's words. It is stamped with the moment it was written and
   can never be backdated: a call recorded after the fact is worthless as evidence.
2. **The baseline** is the game's average over the three complete days before the call. The
   **outcome** is the average over the three complete days ending exactly one horizon later.
   Horizons are whole weeks so that both windows cover the same weekdays; otherwise a Friday
   call checked on a Sunday would look like growth for almost every game.
3. **Checking** happens automatically once the outcome days are complete. Plain ratio:
   +20 % or more is "grew", -20 % or more is "fell", anything between is "held". If the game
   has no data by a few days after the due date (it dropped out of tracking), the prediction is
   marked *unresolvable*. Those are counted separately, never quietly dropped: a game fading
   out of sight is itself an outcome.
4. Each prediction also stores **what the method said at that moment** (its momentum score and
   category lists). Once enough predictions are checked, the owner's hit rate can be put next
   to the method's own on the very same games. That is the human baseline the plan asks for.

A lesson can be added to any checked prediction. It is free text and always opinion.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from marketintel.analysis.daily import daily_values
from marketintel.analysis.engine import latest_run
from marketintel.analysis.params import MethodParams
from marketintel.timeutil import DAY, day_start

Expect = Literal["grow", "hold", "fall"]
HORIZONS = (7, 14, 28)
MAX_TEXT = 2000


def window_mean(
    conn: sqlite3.Connection, game_id: int, source: str, end_day: int, params: MethodParams
) -> float | None:
    """Mean of the valid days among the three before ``end_day``; needs at least two."""
    _, days = daily_values(conn, game_id, source, end_day - 3 * DAY, end_day, params)
    values = [days[d] for i in (1, 2, 3) if (d := end_day - i * DAY) in days]
    return sum(values) / len(values) if len(values) >= 2 else None


def classify_outcome(ratio: float, params: MethodParams) -> Expect:
    if ratio >= params.journal_grow_ratio:
        return "grow"
    if ratio <= params.journal_fall_ratio:
        return "fall"
    return "hold"


def model_call(snapshot: dict[str, Any], params: MethodParams) -> Expect | None:
    """What the method's momentum score amounted to at the time, as grow / hold / fall."""
    momentum = snapshot.get("momentum")
    if not isinstance(momentum, int | float):
        return None
    if momentum > params.journal_model_band:
        return "grow"
    if momentum < -params.journal_model_band:
        return "fall"
    return "hold"


def _snapshot(conn: sqlite3.Connection, run: sqlite3.Row | None, game_id: int) -> dict[str, Any]:
    if run is None:
        return {}
    row = conn.execute(
        "SELECT growth, slope14, momentum, confidence, labels FROM game_scores"
        " WHERE score_run_id = ? AND game_id = ?",
        (run["score_run_id"], game_id),
    ).fetchone()
    categories = [
        str(r[0])
        for r in conn.execute(
            "SELECT category FROM category_members WHERE score_run_id = ? AND game_id = ?",
            (run["score_run_id"], game_id),
        )
    ]
    snapshot: dict[str, Any] = {
        "method_version": run["method_version"],
        "score_run_id": run["score_run_id"],
        "categories": categories,
    }
    if row is not None:
        snapshot.update(
            growth=row["growth"],
            slope14=row["slope14"],
            momentum=row["momentum"],
            confidence=row["confidence"],
            labels=json.loads(row["labels"]),
        )
    return snapshot


def create(
    conn: sqlite3.Connection,
    params: MethodParams,
    source: str,
    game_id: int,
    *,
    expect: str,
    horizon_days: int,
    reasoning: str,
    now: int,
) -> int:
    """Record a prediction (call inside a transaction). ``now`` must be the real clock."""
    if expect not in ("grow", "hold", "fall"):
        raise ValueError("expect must be grow, hold or fall")
    if horizon_days not in HORIZONS:
        raise ValueError(f"the horizon must be one of {HORIZONS} days (whole weeks)")
    text = reasoning.strip()
    if not text:
        raise ValueError("say why: a prediction without a reason teaches nothing later")
    if len(text) > MAX_TEXT:
        raise ValueError(f"the reasoning can be at most {MAX_TEXT} characters")
    run = latest_run(conn, source)
    today = day_start(now)
    # The latest day boundary the scores consider complete; never later than today.
    baseline_day = min(int(run["anchor_day"]), today) if run is not None else today
    baseline = window_mean(conn, game_id, source, baseline_day, params)
    if baseline is None or baseline <= 0:
        raise ValueError(
            "this game has no recent player data, so a prediction about it could never be "
            "checked (watch it first, so that it is followed)"
        )
    cur = conn.execute(
        "INSERT INTO predictions (game_id, source, made_at, horizon_days, baseline_day, due_day,"
        " expect, reasoning, baseline_players, method_snapshot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            game_id,
            source,
            now,
            horizon_days,
            baseline_day,
            baseline_day + horizon_days * DAY,
            expect,
            text,
            baseline,
            json.dumps(_snapshot(conn, run, game_id), sort_keys=True),
        ),
    )
    return int(cur.lastrowid or 0)


def check_due(
    conn: sqlite3.Connection, params: MethodParams, source: str, now: int
) -> dict[str, int]:
    """Settle every open prediction whose outcome days are over (call inside a transaction)."""
    counts = {"checked": 0, "unresolvable": 0, "waiting": 0}
    rows = conn.execute(
        "SELECT prediction_id, game_id, due_day, expect, baseline_players FROM predictions"
        " WHERE status = 'open' AND source = ? AND due_day <= ?",
        (source, day_start(now)),
    ).fetchall()
    for r in rows:
        outcome = window_mean(conn, int(r["game_id"]), source, int(r["due_day"]), params)
        if outcome is None:
            if now >= int(r["due_day"]) + params.journal_grace_days * DAY:
                conn.execute(
                    "UPDATE predictions SET status = 'unresolvable', checked_at = ?"
                    " WHERE prediction_id = ?",
                    (now, r["prediction_id"]),
                )
                counts["unresolvable"] += 1
            else:
                counts["waiting"] += 1  # the history fetch may simply not have run yet
            continue
        ratio = outcome / float(r["baseline_players"])
        actual = classify_outcome(ratio, params)
        conn.execute(
            "UPDATE predictions SET status = 'checked', checked_at = ?, outcome_players = ?,"
            " outcome_ratio = ?, actual = ?, correct = ? WHERE prediction_id = ?",
            (now, outcome, ratio, actual, int(actual == r["expect"]), r["prediction_id"]),
        )
        counts["checked"] += 1
    return counts


def set_lesson(conn: sqlite3.Connection, prediction_id: int, lesson: str | None) -> bool:
    text = (lesson or "").strip()
    if len(text) > MAX_TEXT:
        raise ValueError(f"a lesson can be at most {MAX_TEXT} characters")
    cur = conn.execute(
        "UPDATE predictions SET lesson = ? WHERE prediction_id = ?", (text or None, prediction_id)
    )
    return cur.rowcount > 0


def list_predictions(
    conn: sqlite3.Connection, source: str, params: MethodParams, game_id: int | None = None
) -> list[dict[str, Any]]:
    """Predictions, newest first, each with the game's name and the method's call at the time."""
    rows = conn.execute(
        "SELECT p.*, (SELECT m.name FROM game_metadata m WHERE m.game_id = p.game_id"
        "   AND m.name IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1) AS game_name"
        " FROM predictions p WHERE p.source = ? AND (? IS NULL OR p.game_id = ?)"
        " ORDER BY p.made_at DESC, p.prediction_id DESC",
        (source, game_id, game_id),
    ).fetchall()
    out = []
    for r in rows:
        snapshot = json.loads(r["method_snapshot"])
        item = {k: r[k] for k in r.keys() if k != "method_snapshot"}  # noqa: SIM118 (sqlite3.Row)
        item["correct"] = None if r["correct"] is None else bool(r["correct"])
        item["method_momentum"] = snapshot.get("momentum")
        item["method_categories"] = snapshot.get("categories", [])
        item["method_call"] = model_call(snapshot, params)
        out.append(item)
    return out


def summary(predictions: list[dict[str, Any]]) -> dict[str, Any]:
    """Hit rates: the owner's, and the method's own call on the same checked predictions."""
    checked = [p for p in predictions if p["status"] == "checked"]
    correct = sum(1 for p in checked if p["correct"])
    with_model = [p for p in checked if p["method_call"] is not None]
    model_correct = sum(1 for p in with_model if p["method_call"] == p["actual"])
    return {
        "open": sum(1 for p in predictions if p["status"] == "open"),
        "checked": len(checked),
        "unresolvable": sum(1 for p in predictions if p["status"] == "unresolvable"),
        "correct": correct,
        "hit_rate": correct / len(checked) if checked else None,
        "method_checked": len(with_model),
        "method_correct": model_correct,
        "method_hit_rate": model_correct / len(with_model) if with_model else None,
    }
