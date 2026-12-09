"""Unusual player counts end to end: a planted flat count through a scoring run, and the CLI."""

from __future__ import annotations

import json
import sqlite3

import pytest

from marketintel.analysis.engine import run_analysis
from marketintel.analysis.params import MethodParams
from marketintel.analysis.unusual import FLAT_DAY, LABEL, LONG_SESSIONS
from marketintel.cli import main
from marketintel.config import Settings
from marketintel.db.connection import transaction
from marketintel.gameplay import tagging, trust
from marketintel.gameplay.taxonomy import load_taxonomy

from ..conftest import Seeded

P = MethodParams()
TAX = load_taxonomy()


def _plant_flat_count(conn: sqlite3.Connection, players: float) -> tuple[int, str]:
    """Turn one tagged, hourly-followed game into a count that never moves. Returns (game, tag)."""
    game_id, term = conn.execute(
        "SELECT t.game_id, t.term FROM game_tags t JOIN games g ON g.game_id = t.game_id"
        " WHERE g.tier = 'hot' AND t.term IN (SELECT term FROM game_tags GROUP BY term"
        " HAVING COUNT(DISTINCT game_id) >= ?) ORDER BY t.game_id LIMIT 1",
        (P.tag_min_games,),
    ).fetchone()
    conn.execute(
        "UPDATE series_versions SET players_avg = ?, players_peak = ?, players_low = ?"
        " WHERE game_id = ? AND resolution = 'hour'",
        (players, players, players, game_id),
    )
    conn.commit()
    return int(game_id), str(term)


def test_a_flat_count_is_flagged_and_set_aside_until_the_owner_says_otherwise(
    seeded_copy: sqlite3.Connection, seeded: Seeded
) -> None:
    conn = seeded_copy
    tagging.auto_tag(conn, TAX, "synthetic", seeded.now)
    game_id, term = _plant_flat_count(conn, 400_000.0)

    run = run_analysis(conn, P, "synthetic", seeded.now)
    score = conn.execute(
        "SELECT labels, components FROM game_scores WHERE score_run_id = ? AND game_id = ?",
        (run.score_run_id, game_id),
    ).fetchone()
    components = json.loads(score["components"])
    assert LABEL in json.loads(score["labels"])
    # Both signs fire, as they would for a real bot farm: the count never moves, and the
    # game's visit counter (untouched here) is far too small for that many players.
    assert components["count_signs"] == [FLAT_DAY, LONG_SESSIONS]
    assert components["swing_ratio"] == 1.0
    # No other fictional game is flagged: their counts all rise and fall over the day.
    assert [f.game_id for f in run.features if LABEL in f.labels] == [game_id]

    demand = conn.execute(
        "SELECT * FROM tag_demand WHERE score_run_id = ? AND term = ?", (run.score_run_id, term)
    ).fetchone()
    assert demand["set_aside_games"] == 1
    if demand["players"] is not None:  # the full total still holds the game; the trusted one not
        assert demand["players"] - (demand["players_trusted"] or 0.0) > 300_000

    # The owner knows better: people really do idle there. The flag stays, the totals count it.
    with transaction(conn):
        trust.set_mark(conn, game_id, "trust", now=seeded.now, note="an idle game, checked")
    again = run_analysis(conn, P, "synthetic", seeded.now)
    kept = conn.execute(
        "SELECT * FROM tag_demand WHERE score_run_id = ? AND term = ?", (again.score_run_id, term)
    ).fetchone()
    assert kept["set_aside_games"] == 0 and kept["players_trusted"] == kept["players"]
    assert LABEL in next(f for f in again.features if f.game_id == game_id).labels

    with pytest.raises(ValueError, match="distrust, trust"):
        trust.set_mark(conn, game_id, "maybe", now=seeded.now)
    with pytest.raises(sqlite3.IntegrityError):  # a mark needs a game that exists
        trust.set_mark(conn, 999_999_999, "trust", now=seeded.now)


def test_cli_count_marks(capsys: pytest.CaptureFixture[str], settings: Settings) -> None:
    assert main(["demo", "seed", "--games", "40", "--days", "4"]) == 0
    conn = sqlite3.connect(settings.db_path("demo"))
    place, name = conn.execute(
        "SELECT g.place_id, (SELECT name FROM game_metadata m WHERE m.game_id = g.game_id"
        " ORDER BY ingested_at DESC LIMIT 1) FROM games g WHERE g.tier = 'hot' LIMIT 1"
    ).fetchone()
    conn.close()
    capsys.readouterr()

    assert main(["count", "list"]) == 0
    assert "No player count is flagged" in capsys.readouterr().out

    assert main(["count", "distrust", str(place), "--note", "never moves"]) == 0
    out = capsys.readouterr().out
    assert f"You distrust the player count of {name}" in out and "left out" in out
    assert main(["count", "list"]) == 0
    out = capsys.readouterr().out
    assert name in out and "you distrust it; set aside" in out and "your note: never moves" in out

    assert main(["count", "trust", str(place)]) == 0 and "stay in" in capsys.readouterr().out
    assert main(["count", "list"]) == 0 and "you trust it; counted" in capsys.readouterr().out
    assert main(["count", "clear", str(place)]) == 0 and "Mark removed" in capsys.readouterr().out
    assert main(["count", "clear", str(place)]) == 0 and "no mark" in capsys.readouterr().out
    assert main(["count", "distrust", "999999999"]) == 1
    assert main(["count", "distrust", str(place), "--note", "x" * 501]) == 2
    assert main(["tags"]) == 0 and "trusted" in capsys.readouterr().out
