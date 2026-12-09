"""Idea validation (Phase 4): the owner's ideas, the evidence pack, verdicts and the note.

Runs on a private copy of the simulated database, tagged and scored. Every game is fictional.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from marketintel.analysis.engine import run_analysis
from marketintel.api.app import create_app
from marketintel.api.queries import ATTRIBUTION, limitations
from marketintel.cli import main
from marketintel.config import Settings
from marketintel.db.connection import connect, transaction
from marketintel.gameplay import ideas, notes, tagging
from marketintel.gameplay.taxonomy import load_taxonomy
from marketintel.timeutil import DAY, to_iso

from ..conftest import Seeded

TAX = load_taxonomy()
TAGS = ["loop_tycoon", "loop_catching"]


@pytest.fixture
def own(seeded: Seeded, tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, Settings, int]]:
    """A private copy of the seeded database, tagged and scored: (connection, settings, now)."""
    settings = dataclasses.replace(seeded.settings, data_dir=tmp_path / "data")
    settings.data_dir.mkdir()
    source = sqlite3.connect(seeded.settings.db_path("demo"))
    target = sqlite3.connect(settings.db_path("demo"))
    source.backup(target)
    source.close()
    target.close()
    conn = connect(settings.db_path("demo"))
    tagging.auto_tag(conn, TAX, "synthetic", seeded.now)
    run_analysis(conn, settings.method, "synthetic", seeded.now)
    yield conn, settings, seeded.now
    conn.close()


def _new(conn: sqlite3.Connection, now: int, tags: list[str] | None = None) -> int:
    with transaction(conn):
        return ideas.create(
            conn,
            TAX,
            title="Dino Park Tycoon",
            pitch="Build a park, hatch eggs, catch the dinos that break out.",
            tags=TAGS if tags is None else tags,
            now=now,
        )


def _pack(conn: sqlite3.Connection, settings: Settings, idea_id: int, now: int) -> dict[str, Any]:
    return ideas.build_pack(
        conn,
        TAX,
        idea_id,
        source="synthetic",
        mode="demo",
        now=now,
        params=settings.method,
        attribution=ATTRIBUTION["synthetic"],
        limitations=limitations("synthetic"),
    )


# ----------------------------------------------------------------------------- the record


def test_an_idea_is_checked_and_tidied(own: tuple[sqlite3.Connection, Settings, int]) -> None:
    conn, _, now = own
    with transaction(conn):
        idea_id = ideas.create(
            conn,
            TAX,
            title="  Dino Park  ",
            pitch=" Catch them. ",
            notes="   ",
            tags=["loop_catching", "loop_tycoon", "loop_catching"],
            now=now,
        )
    idea = ideas.get(conn, TAX, idea_id)
    assert idea is not None
    assert (idea["title"], idea["pitch"], idea["notes"]) == ("Dino Park", "Catch them.", None)
    # Stored once each, shown in the vocabulary's order (not the order typed).
    assert [t["term"] for t in idea["tags"]] == ["loop_tycoon", "loop_catching"]
    assert (idea["status"], idea["status_at"], idea["reports"]) == ("exploring", None, 0)

    bad: list[dict[str, Any]] = [
        {"title": " ", "pitch": "x"},
        {"title": "x", "pitch": ""},
        {"title": "x" * 121, "pitch": "x"},
        {"title": "x", "pitch": "x", "tags": ["not_a_term"]},
        {"title": "x", "pitch": "x", "tags": list(TAX.terms)[:13]},
        {"title": "x", "pitch": "x", "notes": "n" * 4001},
    ]
    for fields in bad:
        with pytest.raises(ValueError), transaction(conn):  # noqa: PT011 (the message is the rule)
            ideas.create(conn, TAX, now=now, **fields)
    assert len(ideas.list_ideas(conn, TAX)) == 1  # a refused idea leaves nothing behind

    with transaction(conn):
        assert not ideas.update(conn, TAX, 999, title="x", pitch="x", notes=None, tags=[], now=now)
        assert ideas.delete(conn, idea_id)
        assert not ideas.delete(conn, idea_id)
    assert ideas.get(conn, TAX, idea_id) is None


# ----------------------------------------------------------------------------- the evidence


def test_pack_gathers_the_stored_evidence(own: tuple[sqlite3.Connection, Settings, int]) -> None:
    conn, settings, now = own
    idea_id = _new(conn, now, [*TAGS, "act_fishing"])
    pack = _pack(conn, settings, idea_id, now)

    effective = tagging.effective_tags(conn, TAX)
    by_term = {t["term"]: t for t in pack["tags"]}
    assert list(by_term) == ["loop_tycoon", "loop_catching", "act_fishing"]
    for term, row in by_term.items():
        assert row["games"] == sum(1 for terms in effective.values() if term in terms)
    # The demand row is the one the score run stored, not a recomputation.
    run_id = pack["context"]["score_run"]["score_run_id"]
    stored = conn.execute(
        "SELECT games, players, growth FROM tag_demand WHERE score_run_id = ? AND term = ?",
        (run_id, "loop_tycoon"),
    ).fetchone()
    demand = by_term["loop_tycoon"]["demand"]
    assert (demand["games"], demand["players"], demand["growth"]) == tuple(stored)
    assert demand["label"] == "Tycoon"

    # The ladder: fewer games share more tags, and its bottom step is every game with any tag.
    steps = pack["ladder"]
    assert [s["at_least"] for s in steps] == [3, 2, 1]
    assert steps[0]["games"] <= steps[1]["games"] <= steps[2]["games"]
    any_tag = {g for g, terms in effective.items() if terms & set(by_term)}
    assert steps[2]["games"] == len(any_tag)

    rows = pack["comparables"]
    assert 0 < len(rows) <= ideas.COMPARABLES
    keys = [(-len(r["shared"]), -(r["players"] or -1.0)) for r in rows]
    assert keys == sorted(keys)  # most shared tags first, then the biggest
    for r in rows:
        game_id = r["game"]["game_id"]
        assert {s["term"] for s in r["shared"]} == effective[game_id] & set(by_term)
        assert {s["evidence"] for s in r["shared"]} <= {"observed", "hypothesis", "opinion"}
        assert r["note"] is None
    scored = [r for r in rows if r["growth"] is not None]
    assert scored
    assert {r["players_basis"] for r in scored} == {"recent_mean"}
    assert pack["context"]["games_tracked"] == 120
    assert pack["context"]["limitations"] == limitations("synthetic")

    # Nothing was written: building a pack only reads.
    assert conn.execute("SELECT COUNT(*) FROM idea_reports").fetchone()[0] == 0


def test_gaps_say_what_is_not_known(own: tuple[sqlite3.Connection, Settings, int]) -> None:
    conn, settings, now = own
    # A term no fictional name contains, next to one that many do.
    idea_id = _new(conn, now, ["loop_tycoon", "act_cooking"])
    pack = _pack(conn, settings, idea_id, now)
    gaps = "\n".join(pack["gaps"])
    assert "No tracked game carries 'Cooking and serving'" in gaps
    assert "No tracked game carries all 2 tags" in gaps
    assert "not evidence of demand" in gaps
    assert "have not written a play note" in gaps

    # A play note on one of the games answers the last gap, and shows up in the pack.
    game_id = pack["comparables"][0]["game"]["game_id"]
    with transaction(conn):
        notes.add_session(
            conn, TAX, game_id, notes="Tight loop, weak onboarding.", now=now, rating=4
        )
        ideas.set_reference(conn, idea_id, game_id, "  the loop I want  ", now)
    pack = _pack(conn, settings, idea_id, now)
    assert "play note" not in "\n".join(pack["gaps"])
    assert [(n["game"]["game_id"], n["rating"]) for n in pack["notes"]] == [(game_id, 4)]
    assert [(r["game"]["game_id"], r["note"]) for r in pack["references"]] == [
        (game_id, "the loop I want")
    ]

    # An idea without tags finds nothing and says why.
    bare = _new(conn, now, [])
    empty = _pack(conn, settings, bare, now)
    assert (empty["comparables"], empty["ladder"], empty["tags"]) == ([], [], [])
    assert "has no tags" in empty["gaps"][0]

    with pytest.raises(KeyError):
        _pack(conn, settings, 999, now)
    with pytest.raises(ValueError, match="no game"), transaction(conn):
        ideas.set_reference(conn, idea_id, 999_999, None, now)
    with pytest.raises(ValueError, match="no idea"), transaction(conn):
        ideas.set_reference(conn, 999, game_id, None, now)


def test_without_scores_sizes_are_single_readings_and_growth_is_unknown(
    own: tuple[sqlite3.Connection, Settings, int],
) -> None:
    """What a new live database looks like: games and lists, but not enough history to score."""
    conn, settings, now = own
    with transaction(conn):
        for table in ("tag_demand", "category_members", "category_stats", "game_scores"):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM score_runs")
    idea_id = _new(conn, now)
    pack = _pack(conn, settings, idea_id, now)
    assert pack["context"]["score_run"] is None
    assert "No score run exists yet" in pack["gaps"][0]
    assert all(t["demand"] is None for t in pack["tags"])
    assert pack["comparables"]
    for r in pack["comparables"]:
        assert (r["growth"], r["momentum"], r["categories"]) == (None, None, [])
        assert r["players_basis"] in ("latest", None)
        assert r["players"] != 0 or r["players_basis"] == "latest"
    text = ideas.render_markdown(pack, exported_at=now)
    assert "(one reading)" in text
    assert "| unknown |" in text  # growth is shown as unknown, never as 0


# ----------------------------------------------------------------------------- verdicts


def test_a_verdict_is_stored_with_its_evidence_and_never_changes(
    own: tuple[sqlite3.Connection, Settings, int],
) -> None:
    conn, settings, now = own
    idea_id = _new(conn, now)
    pack = _pack(conn, settings, idea_id, now)
    for verdict, reasoning in (("pursue", None), ("pursue", "  "), ("maybe", "because")):
        with pytest.raises(ValueError), transaction(conn):  # noqa: PT011
            ideas.save_report(conn, pack, now=now, verdict=verdict, reasoning=reasoning)
    with transaction(conn):
        plain = ideas.save_report(conn, pack, now=now)  # evidence only, no decision
    idea = ideas.get(conn, TAX, idea_id)
    assert idea is not None
    assert (idea["status"], idea["reports"]) == ("exploring", 1)

    with transaction(conn):
        first = ideas.save_report(
            conn, pack, now=now + 60, verdict="pursue", reasoning="Tycoon demand is broad."
        )
    idea = ideas.get(conn, TAX, idea_id)
    assert idea is not None
    assert (idea["status"], idea["status_at"]) == ("pursue", now + 60)

    # The idea changes afterwards. The saved report keeps what was true when it was written.
    with transaction(conn):
        ideas.update(
            conn, TAX, idea_id, title="Renamed", pitch="New pitch.", notes=None, tags=[], now=now
        )
    saved = ideas.get_report(conn, first)
    assert saved is not None
    assert saved["pack"]["idea"]["title"] == "Dino Park Tycoon"
    assert [t["term"] for t in saved["pack"]["tags"]] == TAGS
    assert saved["pack"] == pack
    assert (saved["verdict"], saved["reasoning"]) == ("pursue", "Tycoon demand is broad.")
    assert saved["method_version"] == settings.method.version

    with transaction(conn):
        later = ideas.save_report(
            conn,
            _pack(conn, settings, idea_id, now + DAY),
            now=now + DAY,
            verdict="park",
            reasoning="Changed my mind.",
        )
    idea = ideas.get(conn, TAX, idea_id)
    assert idea is not None
    assert idea["status"] == "park"  # the newest verdict is the status
    assert [r["report_id"] for r in ideas.list_reports(conn, idea_id)] == [later, first, plain]
    assert ideas.get_report(conn, 999) is None


# ----------------------------------------------------------------------------- the note


def test_the_note_keeps_data_and_opinion_apart(
    own: tuple[sqlite3.Connection, Settings, int],
) -> None:
    conn, settings, now = own
    idea_id = _new(conn, now)
    pack = _pack(conn, settings, idea_id, now)
    # A game name is outside text: it must not be able to break the table or add a heading.
    victim = pack["comparables"][0]["game"]["game_id"]
    with transaction(conn):
        conn.execute(
            "INSERT INTO game_metadata (game_id, source, ingested_at, name, content_hash)"
            " VALUES (?, 'synthetic', ?, ?, 'x')",
            (victim, now + 1, "Evil | Name\n# Injected heading"),
        )
    pack = _pack(conn, settings, idea_id, now + 2)

    text = ideas.render_markdown(pack, exported_at=now + 3)
    lines = text.split("\n")
    assert lines[0] == "---"
    assert 'idea: "Dino Park Tycoon"' in lines
    assert "status: exploring" in lines
    assert "source: synthetic" in lines
    assert "mode: demo" in lines
    assert "Evil \\| Name # Injected heading" in text
    assert "# Injected heading" not in lines
    assert "None yet. The evidence below does not make one for you." in text
    for heading in (
        "## The idea *(your words: opinion)*",
        "## Your verdict *(opinion)*",
        "## What could not be established",
        "## Demand per tag *(hypothesis: tag membership is uncertain)*",
        "## How crowded is the combination *(hypothesis)*",
        "## Closest games *(derived from stored data)*",
        "## Where these numbers come from",
    ):
        assert heading in lines
    assert "Synthetic demo data. Every game here is fictional." in text
    for caveat in limitations("synthetic"):
        assert f"- {caveat}" in lines
    # The tool writes no recommendation of its own anywhere in the note.
    for word in ("recommend", "you should", "good idea", "bad idea", "promising"):
        assert word not in text.lower()

    decided = ideas.render_markdown(
        pack, exported_at=now, verdict="drop", reasoning="Too crowded.", decided_at=now
    )
    assert f"**Drop** on {to_iso(now)[:10]}, given on the evidence below." in decided
    assert "Too crowded." in decided
    assert "status: drop" in decided
    newer = ideas.render_markdown(
        pack,
        exported_at=now,
        verdict="drop",
        reasoning="Too crowded.",
        decided_at=now,
        decided_on_report=7,
    )
    assert "saved as report #7" in newer
    assert "numbers below are newer" in newer


# ----------------------------------------------------------------------------- API and CLI


def test_ideas_through_the_api(own: tuple[sqlite3.Connection, Settings, int]) -> None:
    conn, settings, _ = own
    with TestClient(create_app(settings, "demo", static_dir=None)) as c:
        assert c.get("/api/ideas").json() == []
        body = {"title": "Dino Park Tycoon", "pitch": "Catch the breakouts.", "tags": TAGS}
        refused = c.post("/api/ideas", json={**body, "tags": ["nope"]})
        assert refused.status_code == 422
        assert "unknown taxonomy term" in refused.json()["detail"]
        foreign = c.post("/api/ideas", json=body, headers={"origin": "https://evil.example"})
        assert foreign.status_code == 403
        assert c.get("/api/ideas").json() == []

        created = c.post("/api/ideas", json=body)
        assert created.status_code == 201
        idea_id = created.json()["id"]
        listed = c.get("/api/ideas").json()
        assert [(i["idea_id"], i["status"]) for i in listed] == [(idea_id, "exploring")]

        detail = c.get(f"/api/ideas/{idea_id}").json()
        assert detail["idea"]["title"] == "Dino Park Tycoon"
        assert [t["term"] for t in detail["evidence"]["tags"]] == TAGS
        assert detail["evidence"]["context"]["mode"] == "demo"
        assert detail["evidence"]["comparables"]
        assert detail["reports"] == []
        assert c.get("/api/ideas/999").status_code == 404

        game_id = detail["evidence"]["comparables"][0]["game"]["game_id"]
        ref = f"/api/ideas/{idea_id}/references/{game_id}"
        assert c.put(ref, json={"note": "like this"}).status_code == 204
        assert c.put(f"/api/ideas/{idea_id}/references/999999", json={}).status_code == 404
        assert c.put(f"/api/ideas/999/references/{game_id}", json={}).status_code == 404
        refs = c.get(f"/api/ideas/{idea_id}").json()["evidence"]["references"]
        assert [(r["game"]["game_id"], r["note"]) for r in refs] == [(game_id, "like this")]

        reports = f"/api/ideas/{idea_id}/reports"
        no_reason = c.post(reports, json={"verdict": "pursue"})
        assert no_reason.status_code == 422
        assert "needs your reasoning" in no_reason.json()["detail"]
        assert c.post(reports, json={"verdict": "ship it", "reasoning": "x"}).status_code == 422
        saved = c.post(reports, json={"verdict": "pursue", "reasoning": "Broad demand."})
        assert saved.status_code == 201
        report_id = saved.json()["id"]
        after = c.get(f"/api/ideas/{idea_id}").json()
        assert after["idea"]["status"] == "pursue"
        assert [(r["report_id"], r["verdict"]) for r in after["reports"]] == [(report_id, "pursue")]
        assert c.post("/api/ideas/999/reports", json={}).status_code == 404

        changed = {**body, "title": "Renamed idea", "tags": ["loop_tycoon"]}
        assert c.put(f"/api/ideas/{idea_id}", json=changed).status_code == 204
        assert c.put("/api/ideas/999", json=changed).status_code == 404

        live = c.get(f"/api/export/ideas/{idea_id}.md")
        assert live.status_code == 200
        assert live.headers["content-type"].startswith("text/markdown")
        assert "# Renamed idea" in live.text
        assert f"saved as report #{report_id}" in live.text
        frozen = c.get(f"/api/export/ideas/{idea_id}.md?report_id={report_id}")
        assert "# Dino Park Tycoon" in frozen.text  # the wording it was decided on
        assert "given on the evidence below" in frozen.text
        other = c.post("/api/ideas", json=body).json()["id"]
        assert c.get(f"/api/export/ideas/{other}.md?report_id={report_id}").status_code == 404

        assert c.delete(ref).status_code == 204
        assert c.delete(ref).status_code == 404
        assert c.delete(f"/api/ideas/{idea_id}").status_code == 204
        assert c.delete(f"/api/ideas/{idea_id}").status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM idea_reports").fetchone()[0] == 0  # went with it


def test_idea_commands(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["demo", "seed", "--games", "40", "--days", "1"]) == 0
    capsys.readouterr()
    assert main(["idea", "list"]) == 0
    assert "No ideas yet" in capsys.readouterr().out
    assert main(["idea", "add", "--title", "T", "--pitch", "P", "--tag", "nope"]) == 1
    assert "unknown taxonomy term" in capsys.readouterr().out
    add = ["idea", "add", "--title", "Dino Park", "--pitch", "Catch them.", "--tag", "loop_tycoon"]
    assert main(add) == 0
    assert "idea #1 saved" in capsys.readouterr().out
    assert main(["idea", "show", "1"]) == 0
    shown = capsys.readouterr().out
    assert "# Dino Park" in shown
    assert "## Demand per tag" in shown
    assert main(["idea", "decide", "1", "--verdict", "park"]) == 1  # no --why
    assert "needs your reasoning" in capsys.readouterr().out
    assert main(["idea", "decide", "1", "--verdict", "park", "--why", "Not yet."]) == 0
    assert main(["idea", "save", "1"]) == 0
    assert main(["idea", "edit", "1", "--title", "Dino Park 2"]) == 0
    capsys.readouterr()
    assert main(["idea", "list"]) == 0
    assert "#1 [park] Dino Park 2  (Tycoon)" in capsys.readouterr().out
    out = tmp_path / "note.md"
    assert main(["idea", "export", "1", "--out", str(out)]) == 0
    assert "status: park" in out.read_text(encoding="utf-8")
    assert main(["idea", "export", "1", "--report", "1", "--out", str(out)]) == 0
    assert "# Dino Park\n" in out.read_text(encoding="utf-8")  # the title it was decided under
    assert main(["idea", "show", "1", "--report", "99"]) == 1
    assert main(["idea", "ref", "1", "999999"]) == 1
    assert main(["idea", "show", "7"]) == 1
    assert main(["idea", "delete", "1"]) == 0
    capsys.readouterr()
    assert main(["idea", "list"]) == 0
    assert "No ideas yet" in capsys.readouterr().out
