"""The scoring run end to end: on a simulated database, with no look-ahead, and validated."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest

from marketintel.analysis.categories import CATEGORIES
from marketintel.analysis.engine import (
    analysis_due,
    choose_anchor,
    latest_run,
    load_inputs,
    run_analysis,
    summarise,
)
from marketintel.analysis.features import GameInputs
from marketintel.analysis.params import MethodParams
from marketintel.analysis.validate import format_validation, validate_demo
from marketintel.cli import main
from marketintel.config import Settings
from marketintel.db.connection import connect
from marketintel.timeutil import DAY, HOUR, day_start

from ..conftest import START, Seeded

P = MethodParams()


def test_a_scoring_run_is_stored_with_its_method_and_explanations(
    seeded: Seeded, seeded_conn: sqlite3.Connection
) -> None:
    conn = seeded_conn
    result = run_analysis(conn, P, "synthetic", seeded.now)
    run = latest_run(conn, "synthetic")
    assert run is not None and run["score_run_id"] == result.score_run_id
    assert run["method_version"] == P.version
    assert json.loads(run["params"])["k"] == P.k  # every threshold used is recorded
    assert run["games_with_series"] == len(result.features) > 50
    assert run["games_tracked"] >= run["games_with_series"] >= run["games_scored"] > 0

    stored = conn.execute(
        "SELECT COUNT(*) FROM game_scores WHERE score_run_id = ?", (result.score_run_id,)
    ).fetchone()[0]
    assert stored == len(result.features)
    for category in CATEGORIES:
        listed = conn.execute(
            "SELECT eligible, listed FROM category_stats WHERE score_run_id = ? AND category = ?",
            (result.score_run_id, category),
        ).fetchone()
        members = result.categories[category].members
        assert tuple(listed) == (result.categories[category].eligible, len(members))
        assert [m.rank for m in members] == list(range(1, len(members) + 1))
        assert [m.score for m in members] == sorted((m.score for m in members), reverse=True)
        for m in members:
            assert m.explanation and all(line["text"] for line in m.explanation)
    assert sum(len(r.members) for r in result.categories.values()) > 10

    # Unknown stays NULL in the database: it is never stored as 0.
    unknown = [f for f in result.features if f.growth is None]
    for f in unknown[:5]:
        row = conn.execute(
            "SELECT growth FROM game_scores WHERE score_run_id = ? AND game_id = ?",
            (result.score_run_id, f.game_id),
        ).fetchone()
        assert row[0] is None
    assert conn.execute("SELECT COUNT(*) FROM market_index").fetchone()[0] == len(result.index)
    assert any(f.growth_relative is not None for f in result.features)  # the index reached back

    text = summarise(result, top=1)
    assert "Rapid breakouts" in text and P.version in text


def test_windows_end_on_the_last_complete_day(
    seeded: Seeded, seeded_conn: sqlite3.Connection
) -> None:
    result = run_analysis(seeded_conn, P, "synthetic", seeded.now, store=False)
    assert result.score_run_id is None
    assert result.anchor_day <= day_start(seeded.now)
    assert result.anchor_day % DAY == 0
    hourly = [f for f in result.features if f.basis == "hour" and f.last_day is not None]
    assert hourly and all(f.last_day < result.anchor_day for f in hourly)  # type: ignore[operator]
    # Most followed games have the day before the anchor; that is why it was chosen.
    fresh = sum(1 for f in result.features if f.last_day == result.anchor_day - DAY)
    assert fresh / len(result.features) >= P.anchor_min_fresh_share


def test_anchor_steps_back_when_yesterday_is_not_complete_yet() -> None:
    today = START + 20 * DAY
    now = today + 9 * HOUR

    def game(game_id: int, complete_through: int) -> GameInputs:
        hours = {t: 100.0 for t in range(today - 10 * DAY, complete_through, HOUR)}
        return GameInputs(game_id=game_id, hours=hours, vendor_days={}, first_discovered_at=START)

    # History was last fetched yesterday afternoon: yesterday has only 15 hours for everyone.
    stale = [game(i, today - 9 * HOUR) for i in range(10)]
    assert choose_anchor(stale, now, P) == today - DAY
    # Once most games have been re-fetched today, the anchor moves up to today.
    fresh = [game(i, today + 8 * HOUR) for i in range(9)] + stale[:1]
    assert choose_anchor(fresh, now, P) == today
    assert choose_anchor([], now, P) == today


def test_scores_for_a_past_date_ignore_everything_learned_later(
    seeded: Seeded, seeded_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The look-ahead test: deleting the future must not change a score computed for the past."""
    past = seeded.now - 4 * DAY
    with_future = run_analysis(seeded_conn, P, "synthetic", past, as_known=True, store=False)

    # A copy of the database with every row ingested after `past` removed.
    copy_path = tmp_path / "truncated.db"
    copy = sqlite3.connect(copy_path)
    seeded_conn.backup(copy)
    copy.close()
    truncated = connect(copy_path)
    for table, column in (
        ("series_versions", "ingested_at"),
        ("list_observations", "ingested_at"),
        ("stat_snapshots", "ingested_at"),
        ("game_metadata", "ingested_at"),
        ("change_events", "ingested_at"),
        ("game_sources", "first_discovered_at"),
    ):
        deleted = truncated.execute(f"DELETE FROM {table} WHERE {column} > ?", (past,)).rowcount
        if table != "change_events":  # (fetched weekly: there may be none that recent)
            assert deleted > 0, table  # there really was a future to delete
    without_future = run_analysis(truncated, P, "synthetic", past, as_known=True, store=False)
    truncated.close()

    assert with_future.anchor_day == without_future.anchor_day
    assert len(with_future.features) == len(without_future.features) > 20
    assert [f.components() for f in with_future.features] == [
        f.components() for f in without_future.features
    ]
    for category in CATEGORIES:
        assert [m.game_id for m in with_future.categories[category].members] == [
            m.game_id for m in without_future.categories[category].members
        ]

    # And the past really is different from the present (otherwise this test proves nothing).
    current = run_analysis(seeded_conn, P, "synthetic", seeded.now, store=False)
    assert current.anchor_day > with_future.anchor_day
    assert len(load_inputs(seeded_conn, "synthetic", now=past, params=P, as_known=True)) > 0


def test_old_score_rows_are_pruned_but_category_history_is_kept(
    seeded: Seeded, seeded_conn: sqlite3.Connection
) -> None:
    conn = seeded_conn
    keep_two = dataclasses.replace(P, keep_score_runs=2)
    ids = [run_analysis(conn, keep_two, "synthetic", seeded.now).score_run_id for _ in range(3)]
    kept = {r[0] for r in conn.execute("SELECT DISTINCT score_run_id FROM game_scores")}
    assert ids[0] not in kept and {ids[1], ids[2]} <= kept
    members = {r[0] for r in conn.execute("SELECT DISTINCT score_run_id FROM category_members")}
    assert set(ids) <= members

    assert not analysis_due(conn, "synthetic", seeded.now, P)
    assert analysis_due(conn, "synthetic", seeded.now + P.refresh_minutes * 60, P)
    assert analysis_due(conn, "ccucheck", seeded.now, P)  # never scored


def test_validation_against_the_planted_patterns(
    seeded: Seeded, seeded_conn: sqlite3.Connection
) -> None:
    report = validate_demo(seeded_conn, P, now=seeded.now, evaluations=3, step_days=3)
    assert len(report.dates) == 3

    # Detection: what the rules find in noisy, gappy data is close to what they find in the
    # planted level. (Loose floors: this is a small world and the counts are small.)
    for category in ("sustained_growth", "established", "declining"):
        d = report.detection[category]
        assert d.ideal > 0 and d.listed > 0, category
        assert d.precision is not None and d.precision >= 0.75, category
        assert d.recall is not None and d.recall >= 0.75, category

    # Sustained growth should list planted growers, never planted decliners or flat games.
    sustained = report.confusion["sustained_growth"]
    assert sustained.get("sustained", 0) > 0
    assert sustained.get("decline", 0) == 0 and sustained.get("flat", 0) == 0
    assert set(report.confusion["resurgence"]) <= {"resurgence"}
    assert report.confusion["declining"].get("sustained", 0) == 0

    # Prediction: the momentum ranking agrees with what the planted levels did next.
    for date in report.dates:
        assert date.pool > 50 and 0 < date.base_rate < 1
        rho = date.spearman["momentum"]
        assert rho is not None and rho > 0.3

    text = format_validation(report)
    assert "SYNTHETIC" in text and "not evidence that the method works on real games" in text


def test_cli_analyze_validate_and_scores_after_collect(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MI_DATA_DIR", str(seeded.settings.data_dir))
    assert main(["analyze", "--top", "2"]) == 0
    out = capsys.readouterr().out
    assert "Sustained growth" in out and "windows ending" in out
    assert main(["validate", "--evaluations", "1"]) == 0
    assert "Detection" in capsys.readouterr().out


def test_collect_refreshes_scores_when_they_are_due(
    capsys: pytest.CaptureFixture[str], settings: Settings
) -> None:
    assert main(["demo", "seed", "--games", "40", "--days", "1"]) == 0
    assert "Early signals" in capsys.readouterr().out  # seeding ends with a first scoring run
    assert main(["collect", "--job", "charts"]) == 0
    assert "scores:" not in capsys.readouterr().out  # scored a moment ago: not due yet

    conn = connect(settings.db_path("demo"))
    for table in ("tag_demand", "category_members", "category_stats", "game_scores", "score_runs"):
        conn.execute(f"DELETE FROM {table}")
    conn.close()
    assert main(["collect", "--job", "charts"]) == 0
    assert "scores:" in capsys.readouterr().out  # never scored: collecting brings them up to date
