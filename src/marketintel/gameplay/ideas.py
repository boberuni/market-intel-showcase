"""Idea validation: what does the stored data say about a game idea? (Phase 4)

How it works
------------
An **idea** is the owner's own record: a title, a short pitch, some gameplay tags from the
vocabulary, and optionally a few *reference games* ("like this one"). From that,
:func:`build_pack` assembles an **evidence pack**: plain numbers already in the database,
gathered around the idea. It computes nothing new and it gives no advice.

==================  =======================================================  ============
part of the pack    what it holds                                            evidence
==================  =======================================================  ============
``tags``            per idea tag: how many tracked games carry it, their     hypothesis
                    summed players, and the tag's demand row (Phase 3)
``ladder``          how many games share at least 1, 2, ... all of the       hypothesis
                    idea's tags: a rough picture of crowding
``comparables``     the closest games: most shared tags first, then biggest  derived
``references``      the games the owner named, with the tags they share      derived
``notes``           the owner's play notes on any of those games             opinion
``predictions``     the owner's journal entries on any of those games        opinion
``gaps``            what the pack could **not** establish, in plain words    (statements)
==================  =======================================================  ============

Why "hypothesis": most tags come from words in a game's name (``gameplay/tagging.py``), so any
count of "games with this tag" is a count of a group whose membership is uncertain. Each shared
tag in the pack carries the evidence level of where it came from, and ``gaps`` says so when most
of them are guesses.

**The verdict belongs to the owner.** :func:`save_report` stores the pack exactly as it stood,
optionally with a verdict (pursue, park or drop) and the owner's reasoning. A verdict cannot be
stored without the evidence it was given on, and reports are never edited, so a decision can be
re-read later against what was actually known that day. An idea's status is simply the verdict
of its newest report that has one.

:func:`render_markdown` turns a pack into a note for a research vault. It writes no opinion of
its own: the only judgments in the note are the owner's pitch, notes and verdict.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Sequence
from typing import Any

from marketintel.analysis.engine import latest_run
from marketintel.analysis.params import MethodParams
from marketintel.gameplay import tagging, trust
from marketintel.gameplay.taxonomy import Taxonomy
from marketintel.timeutil import to_iso

VERDICTS = ("pursue", "park", "drop")
MAX_TITLE_CHARS = 120
MAX_PITCH_CHARS = 600
MAX_NOTES_CHARS = 4000
MAX_TAGS = 12
COMPARABLES = 15  # closest games listed in a pack
NOTE_EXCERPT_CHARS = 500

_NAME = (
    "(SELECT m.name FROM game_metadata m WHERE m.game_id = g.game_id AND m.name IS NOT NULL"
    " ORDER BY m.ingested_at DESC LIMIT 1)"
)
_GENRE = (
    "(SELECT m.category FROM game_metadata m WHERE m.game_id = g.game_id"
    " AND m.category IS NOT NULL ORDER BY m.ingested_at DESC LIMIT 1)"
)
_STATUS = (
    "(SELECT r.verdict FROM idea_reports r WHERE r.idea_id = i.idea_id AND r.verdict IS NOT NULL"
    " ORDER BY r.created_at DESC, r.report_id DESC LIMIT 1)"
)
_STATUS_AT = (
    "(SELECT r.created_at FROM idea_reports r WHERE r.idea_id = i.idea_id"
    " AND r.verdict IS NOT NULL ORDER BY r.created_at DESC, r.report_id DESC LIMIT 1)"
)
_RUN_KEYS = (
    "score_run_id",
    "method_version",
    "computed_at",
    "anchor_day",
    "games_tracked",
    "games_with_series",
    "games_scored",
    "index_days",
)
_DEMAND_KEYS = (
    "games",
    "scored",
    "players",
    "players_share",
    "growth",
    "growth_relative",
    "growing_share",
    "new_entrants",
    "top3_share",
    "hhi",
    "median_likes",
    "median_update_age_days",
    "set_aside_games",
    "players_trusted",
    "growth_trusted",
)


# --------------------------------------------------------------------------- the owner's record


def _clean(
    taxonomy: Taxonomy, title: str, pitch: str, notes: str | None, tags: Sequence[str]
) -> tuple[str, str, str | None, list[str]]:
    """Check an idea's fields and return them tidied. Raises ``ValueError`` with the reason."""
    title, pitch = title.strip(), pitch.strip()
    notes = notes.strip() if notes else None
    if not title:
        raise ValueError("an idea needs a title")
    if len(title) > MAX_TITLE_CHARS:
        raise ValueError(f"a title can be at most {MAX_TITLE_CHARS} characters")
    if not pitch:
        raise ValueError("an idea needs a pitch: what does the player do?")
    if len(pitch) > MAX_PITCH_CHARS:
        raise ValueError(f"a pitch can be at most {MAX_PITCH_CHARS} characters")
    if notes is not None and len(notes) > MAX_NOTES_CHARS:
        raise ValueError(f"notes can be at most {MAX_NOTES_CHARS} characters")
    terms = list(dict.fromkeys(tags))
    unknown = [t for t in terms if t not in taxonomy]
    if unknown:
        raise ValueError(f"unknown taxonomy term(s): {', '.join(unknown)}")
    if len(terms) > MAX_TAGS:
        raise ValueError(f"an idea can have at most {MAX_TAGS} tags; pick the ones that define it")
    return title, pitch, notes or None, terms


def _set_tags(conn: sqlite3.Connection, idea_id: int, terms: Sequence[str]) -> None:
    conn.execute("DELETE FROM idea_tags WHERE idea_id = ?", (idea_id,))
    conn.executemany(
        "INSERT INTO idea_tags (idea_id, term) VALUES (?, ?)", [(idea_id, t) for t in terms]
    )


def create(
    conn: sqlite3.Connection,
    taxonomy: Taxonomy,
    *,
    title: str,
    pitch: str,
    notes: str | None = None,
    tags: Sequence[str] = (),
    now: int,
) -> int:
    """Store a new idea (call inside a transaction). Returns its id."""
    title, pitch, notes, terms = _clean(taxonomy, title, pitch, notes, tags)
    cur = conn.execute(
        "INSERT INTO ideas (title, pitch, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (title, pitch, notes, now, now),
    )
    idea_id = int(cur.lastrowid or 0)
    _set_tags(conn, idea_id, terms)
    return idea_id


def update(
    conn: sqlite3.Connection,
    taxonomy: Taxonomy,
    idea_id: int,
    *,
    title: str,
    pitch: str,
    notes: str | None,
    tags: Sequence[str],
    now: int,
) -> bool:
    """Replace an idea's text and tags. Saved reports keep the wording they were made with."""
    title, pitch, notes, terms = _clean(taxonomy, title, pitch, notes, tags)
    cur = conn.execute(
        "UPDATE ideas SET title = ?, pitch = ?, notes = ?, updated_at = ? WHERE idea_id = ?",
        (title, pitch, notes, now, idea_id),
    )
    if cur.rowcount == 0:
        return False
    _set_tags(conn, idea_id, terms)
    return True


def delete(conn: sqlite3.Connection, idea_id: int) -> bool:
    """Delete an idea with its tags, references and saved reports. There is no undo."""
    for table in ("idea_reports", "idea_refs", "idea_tags"):
        conn.execute(f"DELETE FROM {table} WHERE idea_id = ?", (idea_id,))
    return conn.execute("DELETE FROM ideas WHERE idea_id = ?", (idea_id,)).rowcount > 0


def exists(conn: sqlite3.Connection, idea_id: int) -> bool:
    row = conn.execute("SELECT 1 FROM ideas WHERE idea_id = ?", (idea_id,)).fetchone()
    return row is not None


def set_reference(
    conn: sqlite3.Connection, idea_id: int, game_id: int, note: str | None, now: int
) -> None:
    """Name a game as a reference for an idea, or change the note on it."""
    if not exists(conn, idea_id):
        raise ValueError(f"no idea {idea_id}")
    if conn.execute("SELECT 1 FROM games WHERE game_id = ?", (game_id,)).fetchone() is None:
        raise ValueError(f"no game {game_id}")
    text = note.strip() if note else None
    if text is not None and len(text) > NOTE_EXCERPT_CHARS:
        raise ValueError(f"a reference note can be at most {NOTE_EXCERPT_CHARS} characters")
    conn.execute(
        "INSERT INTO idea_refs (idea_id, game_id, note, added_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (idea_id, game_id) DO UPDATE SET note = excluded.note",
        (idea_id, game_id, text or None, now),
    )
    conn.execute("UPDATE ideas SET updated_at = ? WHERE idea_id = ?", (now, idea_id))


def remove_reference(conn: sqlite3.Connection, idea_id: int, game_id: int) -> bool:
    cur = conn.execute(
        "DELETE FROM idea_refs WHERE idea_id = ? AND game_id = ?", (idea_id, game_id)
    )
    return cur.rowcount > 0


def _tag_rows(taxonomy: Taxonomy, terms: Sequence[str]) -> list[dict[str, Any]]:
    """Idea tags in vocabulary order. A term the vocabulary no longer has keeps its key as label."""
    order = {key: i for i, key in enumerate(taxonomy.terms)}
    out = []
    for term in sorted(terms, key=lambda t: (order.get(t, len(order)), t)):
        info = taxonomy.terms.get(term)
        out.append(
            {
                "term": term,
                "label": info.label if info else term,
                "facet_title": taxonomy.facets[info.facet]
                if info
                else "No longer in the vocabulary",
            }
        )
    return out


def _idea_row(conn: sqlite3.Connection, taxonomy: Taxonomy, row: sqlite3.Row) -> dict[str, Any]:
    idea_id = int(row["idea_id"])
    terms = [
        str(r[0]) for r in conn.execute("SELECT term FROM idea_tags WHERE idea_id = ?", (idea_id,))
    ]
    return {
        "idea_id": idea_id,
        "title": row["title"],
        "pitch": row["pitch"],
        "notes": row["notes"],
        "status": row["status"] or "exploring",
        "status_at": row["status_at"],
        "tags": _tag_rows(taxonomy, terms),
        "references": int(row["refs"]),
        "reports": int(row["reports"]),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


_IDEA_SELECT = (
    f"SELECT i.*, {_STATUS} AS status, {_STATUS_AT} AS status_at,"
    " (SELECT COUNT(*) FROM idea_refs x WHERE x.idea_id = i.idea_id) AS refs,"
    " (SELECT COUNT(*) FROM idea_reports x WHERE x.idea_id = i.idea_id) AS reports"
    " FROM ideas i"
)


def get(conn: sqlite3.Connection, taxonomy: Taxonomy, idea_id: int) -> dict[str, Any] | None:
    row = conn.execute(f"{_IDEA_SELECT} WHERE i.idea_id = ?", (idea_id,)).fetchone()
    return None if row is None else _idea_row(conn, taxonomy, row)


def list_ideas(conn: sqlite3.Connection, taxonomy: Taxonomy) -> list[dict[str, Any]]:
    """Every idea, most recently changed first."""
    rows = conn.execute(f"{_IDEA_SELECT} ORDER BY i.updated_at DESC, i.idea_id DESC").fetchall()
    return [_idea_row(conn, taxonomy, r) for r in rows]


# --------------------------------------------------------------------------- the evidence pack


def _game_refs(conn: sqlite3.Connection, game_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    if not game_ids:
        return {}
    marks = ",".join("?" * len(game_ids))
    return {
        int(r["game_id"]): {
            "game_id": int(r["game_id"]),
            "place_id": r["place_id"],
            "name": r["name"],
            "genre": r["genre"],
            "tier": r["tier"],
        }
        for r in conn.execute(
            f"SELECT g.game_id, g.place_id, g.tier, {_NAME} AS name, {_GENRE} AS genre"
            f" FROM games g WHERE g.game_id IN ({marks})",
            list(game_ids),
        )
    }


def _shared(
    conn: sqlite3.Connection, taxonomy: Taxonomy, game_id: int, idea_terms: Sequence[str]
) -> list[dict[str, Any]]:
    """The idea's tags that apply to a game, each with the evidence level of where it came from."""
    wanted = set(idea_terms)
    return [
        {"term": t["term"], "label": t["label"], "evidence": t["evidence"]}
        for t in tagging.game_tags(conn, taxonomy, game_id)
        if t["status"] == "applied" and t["term"] in wanted
    ]


def build_pack(
    conn: sqlite3.Connection,
    taxonomy: Taxonomy,
    idea_id: int,
    *,
    source: str,
    mode: str,
    now: int,
    params: MethodParams,
    attribution: str,
    limitations: Sequence[str],
) -> dict[str, Any]:
    """Gather the stored evidence around one idea. Read-only; see the module docstring."""
    idea = get(conn, taxonomy, idea_id)
    if idea is None:
        raise KeyError(f"no idea {idea_id}")
    run = latest_run(conn, source)
    run_id = int(run["score_run_id"]) if run is not None else None
    idea_terms = [t["term"] for t in idea["tags"] if t["term"] in taxonomy]
    retired = [t["term"] for t in idea["tags"] if t["term"] not in taxonomy]

    tracked = {
        int(r[0])
        for r in conn.execute("SELECT game_id FROM game_sources WHERE source = ?", (source,))
    }
    tags_by_game = tagging.effective_tags(conn, taxonomy)
    scores = {
        int(r["game_id"]): r
        for r in conn.execute(
            "SELECT game_id, recent_mean, growth, slope14, momentum, confidence, labels"
            " FROM game_scores WHERE score_run_id = ?",
            (run_id,),
        )
    }
    # The newest player count we were ever told for each game: used when a game has no score.
    latest = {
        int(r[0]): float(r[1])
        for r in conn.execute(
            "SELECT game_id, players_now, MAX(ingested_at) FROM stat_snapshots"
            " WHERE source = ? AND players_now IS NOT NULL GROUP BY game_id",
            (source,),
        )
    }

    def size(game_id: int) -> tuple[float | None, str | None]:
        score = scores.get(game_id)
        if score is not None and score["recent_mean"] is not None:
            return float(score["recent_mean"]), "recent_mean"
        if game_id in latest:
            return latest[game_id], "latest"
        return None, None

    def players_of(game_ids: Sequence[int]) -> float | None:
        known = [s for s in (size(g)[0] for g in game_ids) if s is not None]
        return sum(known) if known else None

    wanted = set(idea_terms)
    overlap = {g: wanted & tags_by_game.get(g, set()) for g in tracked}
    overlap = {g: terms for g, terms in overlap.items() if terms}

    demand: dict[str, dict[str, Any]] = {}
    if run_id is not None:
        for r in conn.execute("SELECT * FROM tag_demand WHERE score_run_id = ?", (run_id,)):
            demand[str(r["term"])] = {k: r[k] for k in _DEMAND_KEYS}
    tag_rows = []
    for t in _tag_rows(taxonomy, idea_terms):
        carriers = [g for g, terms in overlap.items() if t["term"] in terms]
        info = taxonomy.terms[t["term"]]
        row = demand.get(t["term"])
        tag_rows.append(
            {
                **t,
                "games": len(carriers),
                "players": players_of(carriers),
                "demand": None
                if row is None
                else {
                    **row,
                    "term": t["term"],
                    "label": info.label,
                    "facet": info.facet,
                    "facet_title": t["facet_title"],
                },
            }
        )

    ladder = []
    for n in range(len(idea_terms), 0, -1):
        members = [g for g, terms in overlap.items() if len(terms) >= n]
        ladder.append({"at_least": n, "games": len(members), "players": players_of(members)})

    ranked = sorted(overlap, key=lambda g: (-len(overlap[g]), -(size(g)[0] or -1.0), g))
    closest = ranked[:COMPARABLES]
    ref_rows = conn.execute(
        "SELECT game_id, note FROM idea_refs WHERE idea_id = ? ORDER BY added_at, game_id",
        (idea_id,),
    ).fetchall()
    ref_ids = [int(r["game_id"]) for r in ref_rows]
    shown = list(dict.fromkeys([*closest, *ref_ids]))
    refs = _game_refs(conn, shown)
    member_of: dict[int, list[str]] = {}
    if run_id is not None and shown:
        marks = ",".join("?" * len(shown))
        for game_id, key in conn.execute(
            f"SELECT game_id, category FROM category_members WHERE score_run_id = ?"
            f" AND game_id IN ({marks}) ORDER BY category",
            (run_id, *shown),
        ):
            member_of.setdefault(int(game_id), []).append(str(key))

    count_marks = trust.marks(conn)

    def game_row(game_id: int, note: str | None = None) -> dict[str, Any]:
        score = scores.get(game_id)
        players, basis = size(game_id)
        mark = count_marks.get(game_id)
        return {
            "game": refs[game_id],
            "shared": _shared(conn, taxonomy, game_id, idea_terms),
            "players": players,
            "players_basis": basis,
            "growth": score["growth"] if score is not None else None,
            "slope14": score["slope14"] if score is not None else None,
            "momentum": score["momentum"] if score is not None else None,
            "confidence": score["confidence"] if score is not None else None,
            # With the owner's count mark applied: "unusual count" or "count distrusted" is
            # shown on the game, so a big number in this table is not read at face value.
            "labels": trust.shown_labels(
                json.loads(score["labels"]) if score is not None and score["labels"] else [],
                mark.mark if mark else None,
            ),
            "categories": member_of.get(game_id, []),
            "note": note,
        }

    comparables = [game_row(g) for g in closest if g in refs]
    references = [
        game_row(int(r["game_id"]), r["note"]) for r in ref_rows if int(r["game_id"]) in refs
    ]

    notes: list[dict[str, Any]] = []
    predictions: list[dict[str, Any]] = []
    if shown:
        marks = ",".join("?" * len(shown))
        for r in conn.execute(
            f"SELECT game_id, played_at, rating, minutes, notes FROM play_sessions"
            f" WHERE game_id IN ({marks}) ORDER BY played_at DESC, session_id DESC LIMIT 10",
            shown,
        ):
            text = str(r["notes"])
            notes.append(
                {
                    "game": refs[int(r["game_id"])],
                    "played_at": int(r["played_at"]),
                    "rating": r["rating"],
                    "minutes": r["minutes"],
                    "notes": text
                    if len(text) <= NOTE_EXCERPT_CHARS
                    else text[: NOTE_EXCERPT_CHARS - 1] + "…",
                }
            )
        for r in conn.execute(
            f"SELECT game_id, made_at, expect, horizon_days, status, actual, correct"
            f" FROM predictions WHERE source = ? AND game_id IN ({marks})"
            f" ORDER BY made_at DESC, prediction_id DESC LIMIT 10",
            (source, *shown),
        ):
            predictions.append(
                {
                    "game": refs[int(r["game_id"])],
                    "made_at": int(r["made_at"]),
                    "expect": r["expect"],
                    "horizon_days": int(r["horizon_days"]),
                    "status": r["status"],
                    "actual": r["actual"],
                    "correct": None if r["correct"] is None else bool(r["correct"]),
                }
            )

    gaps: list[str] = []
    if not idea_terms:
        gaps.append(
            "This idea has no tags, so no comparable games can be found. Add the tags that "
            "describe what the player does."
        )
    for term in retired:
        gaps.append(f"The tag '{term}' is no longer in the vocabulary and was ignored.")
    if run is None:
        gaps.append("No score run exists yet, so growth is unknown for every game.")
    elif int(run["games_scored"]) == 0:
        gaps.append(
            "The latest score run could not score any game: there is not enough history yet "
            f"(growth needs {params.min_days_growth} valid days). Sizes below are single readings."
        )
    for t in tag_rows:
        d = t["demand"]
        if d is not None and d["set_aside_games"]:
            n = d["set_aside_games"]
            without = (
                "no trusted players are left"
                if d["players_trusted"] is None
                else f"it has about {d['players_trusted']:,.0f} players"
            )
            total = "" if d["players"] is None else f", not {d['players']:,.0f}"
            gaps.append(
                f"{n} game{'s' if n != 1 else ''} under '{t['label']}' "
                f"{'have player counts' if n != 1 else 'has a player count'} that looks unusual "
                f"or that you distrust. Without {'them' if n != 1 else 'it'} {without}{total}. "
                "An unusual count can be bots or idle players; the data cannot tell which."
            )
        if t["demand"] is None and run is not None:
            if t["games"] < params.tag_min_games:
                count = (
                    "No tracked game carries"
                    if t["games"] == 0
                    else "Only 1 tracked game carries"
                    if t["games"] == 1
                    else f"Only {t['games']} tracked games carry"
                )
                gaps.append(
                    f"{count} '{t['label']}' (a tag needs {params.tag_min_games} games), so "
                    "there is no demand figure for it."
                )
            else:
                gaps.append(
                    f"'{t['label']}' has no demand figure in the latest score run. Run "
                    "`mi analyze` to refresh it."
                )
    if len(idea_terms) > 1 and ladder and ladder[0]["games"] == 0:
        gaps.append(
            f"No tracked game carries all {len(idea_terms)} tags. That can mean an open niche, "
            "or that tags are too sparse to tell. By itself it is not evidence of demand."
        )
    shared_all = [s for row in comparables for s in row["shared"]]
    guessed = [s for s in shared_all if s["evidence"] == "hypothesis"]
    if shared_all and len(guessed) * 2 > len(shared_all):
        gaps.append(
            f"{len(guessed)} of the {len(shared_all)} tag matches on the closest games are guesses "
            "from words in a name. Play the top ones and confirm or reject their tags before "
            "trusting these counts."
        )
    if comparables and not notes:
        gaps.append("You have not written a play note on any of these games.")

    return {
        "idea": idea,
        "context": {
            "source": source,
            "mode": mode,
            "data_as_of": now,
            "score_run": None if run is None else {k: run[k] for k in _RUN_KEYS},
            "taxonomy_version": taxonomy.version,
            "games_tracked": len(tracked),
            "attribution": attribution,
            "limitations": list(limitations),
        },
        "tags": tag_rows,
        "ladder": ladder,
        "comparables": comparables,
        "references": references,
        "notes": notes,
        "predictions": predictions,
        "gaps": gaps,
    }


# --------------------------------------------------------------------------- saved reports


def save_report(
    conn: sqlite3.Connection,
    pack: dict[str, Any],
    *,
    now: int,
    verdict: str | None = None,
    reasoning: str | None = None,
) -> int:
    """Store a pack as it stands, optionally with the owner's verdict (call in a transaction)."""
    reason = reasoning.strip() if reasoning else None
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError(f"a verdict must be one of: {', '.join(VERDICTS)}")
    if verdict is not None and not reason:
        raise ValueError("a verdict needs your reasoning: why this decision, on this evidence?")
    if reason is not None and len(reason) > MAX_NOTES_CHARS:
        raise ValueError(f"reasoning can be at most {MAX_NOTES_CHARS} characters")
    context = pack["context"]
    run = context["score_run"]
    cur = conn.execute(
        "INSERT INTO idea_reports (idea_id, created_at, source, score_run_id, method_version,"
        " taxonomy_version, verdict, reasoning, pack) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            pack["idea"]["idea_id"],
            now,
            context["source"],
            run["score_run_id"] if run else None,
            run["method_version"] if run else None,
            context["taxonomy_version"],
            verdict,
            reason,
            json.dumps(pack, sort_keys=True),
        ),
    )
    return int(cur.lastrowid or 0)


def list_reports(conn: sqlite3.Connection, idea_id: int) -> list[dict[str, Any]]:
    """An idea's saved reports, newest first, without the packs."""
    return [
        dict(r)
        for r in conn.execute(
            "SELECT report_id, idea_id, created_at, source, score_run_id, method_version,"
            " taxonomy_version, verdict, reasoning FROM idea_reports WHERE idea_id = ?"
            " ORDER BY created_at DESC, report_id DESC",
            (idea_id,),
        )
    ]


def get_report(conn: sqlite3.Connection, report_id: int) -> dict[str, Any] | None:
    """One saved report with its pack."""
    row = conn.execute("SELECT * FROM idea_reports WHERE report_id = ?", (report_id,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["pack"] = json.loads(str(row["pack"]))
    return out


# --------------------------------------------------------------------------- the Markdown note


def _people(value: float | None) -> str:
    return "unknown" if value is None else f"{value:,.0f}"


def _growth(value: float | None) -> str:
    """Damped growth G as a signed percentage (see methodology 7.1). Unknown stays unknown."""
    if value is None:
        return "unknown"
    percent = round((math.exp(value) - 1.0) * 100.0)
    return "0%" if percent == 0 else f"{percent:+d}%"


def _share(value: float | None) -> str:
    return "unknown" if value is None else f"{value * 100.0:.0f}%"


def _cell(text: object) -> str:
    """Text made safe for a Markdown table cell (names come from outside and can hold anything)."""
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _game_name(game: dict[str, Any]) -> str:
    return _cell(game["name"] or f"game {game['game_id']}")


def _game_table(rows: Sequence[dict[str, Any]], of: int, *, with_note: bool = False) -> list[str]:
    head = "| Game | Shared tags | Players | Growth | On lists |"
    rule = "|---|---|---|---|---|"
    if with_note:
        head, rule = head + " Your note |", rule + "---|"
    lines = [head, rule]
    for r in rows:
        shared = ", ".join(
            s["label"] + ("" if s["evidence"] != "hypothesis" else " (guess)") for s in r["shared"]
        )
        players = _people(r["players"]) + (
            " (one reading)" if r["players_basis"] == "latest" else ""
        )
        line = (
            f"| {_game_name(r['game'])} | {len(r['shared'])} of {of}: {_cell(shared) or 'none'} "
            f"| {players} | {_growth(r['growth'])} | {_cell(', '.join(r['categories'])) or 'none'} |"
        )
        if with_note:
            line += f" {_cell(r['note'] or '')} |"
        lines.append(line)
    return lines


def render_markdown(
    pack: dict[str, Any],
    *,
    exported_at: int,
    verdict: str | None = None,
    reasoning: str | None = None,
    decided_at: int | None = None,
    decided_on_report: int | None = None,
) -> str:
    """A pack as a Markdown note with front matter. Adds no judgment of its own.

    ``decided_on_report`` is set when the pack is *newer* than the verdict (a fresh export of an
    idea that was judged earlier). The note then says which saved report the verdict belongs to,
    instead of implying it was given on these numbers.
    """
    idea, context = pack["idea"], pack["context"]
    run = context["score_run"]
    n_tags = len(pack["tags"])
    out = [
        "---",
        "type: market-intel-idea",
        f"idea: {json.dumps(idea['title'])}",
        f"status: {verdict or 'exploring'}",
        f"source: {context['source']}",
        f"mode: {context['mode']}",
        f"data_as_of: {to_iso(context['data_as_of'])}",
        f"exported: {to_iso(exported_at)}",
        f"method_version: {run['method_version'] if run else 'none'}",
        f"taxonomy_version: {context['taxonomy_version']}",
        "---",
        "",
        f"# {idea['title']}",
        "",
        "## The idea *(your words: opinion)*",
        "",
        idea["pitch"],
        "",
    ]
    if idea["notes"]:
        out += [idea["notes"], ""]
    out += ["**Tags:** " + (", ".join(t["label"] for t in idea["tags"]) or "none"), ""]

    out += ["## Your verdict *(opinion)*", ""]
    if verdict:
        when = f" on {to_iso(decided_at)[:10]}" if decided_at is not None else ""
        basis = (
            "given on the evidence below."
            if decided_on_report is None
            else f"given on the evidence saved as report #{decided_on_report}. The numbers below "
            "are newer and may differ from what you saw then."
        )
        out += [f"**{verdict.capitalize()}**{when}, {basis}", "", reasoning or "", ""]
    else:
        out += ["None yet. The evidence below does not make one for you.", ""]

    out += ["## What could not be established", ""]
    out += [f"- {g}" for g in pack["gaps"]] or ["- Nothing was flagged."]
    out += [""]

    out += [
        "## Demand per tag *(hypothesis: tag membership is uncertain)*",
        "",
        "| Tag | Tracked games | Their players | Share of all | Growth | Clearly growing | Top 3 hold |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in pack["tags"]:
        d = t["demand"] or {}
        out.append(
            f"| {_cell(t['label'])} | {t['games']} | {_people(t['players'])} "
            f"| {_share(d.get('players_share'))} | {_growth(d.get('growth'))} "
            f"| {_share(d.get('growing_share'))} | {_share(d.get('top3_share'))} |"
        )
    if not pack["tags"]:
        out.append("| (no tags) | | | | | | |")
    out += [
        "",
        "Growth is the change of the tag's summed players between two three-day windows a week "
        'apart. "Top 3 hold" is the share of the tag\'s players in its three biggest games.',
        "",
        "## How crowded is the combination *(hypothesis)*",
        "",
        "| Games sharing at least | Tracked games | Their players |",
        "|---|---|---|",
    ]
    out += [
        f"| {step['at_least']} of {n_tags} tags | {step['games']} | {_people(step['players'])} |"
        for step in pack["ladder"]
    ] or ["| (no tags) | | |"]

    out += ["", "## Closest games *(derived from stored data)*", ""]
    out += _game_table(pack["comparables"], n_tags) if pack["comparables"] else ["None found."]
    out += ["", "## Your reference games", ""]
    out += (
        _game_table(pack["references"], n_tags, with_note=True)
        if pack["references"]
        else ["None named."]
    )

    out += ["", "## Your play notes on these games *(opinion)*", ""]
    for n in pack["notes"]:
        rating = f", rated {n['rating']}/5" if n["rating"] is not None else ""
        out.append(
            f"- **{_game_name(n['game'])}** ({to_iso(n['played_at'])[:10]}{rating}): {n['notes']}"
        )
    if not pack["notes"]:
        out.append("None.")

    if pack["predictions"]:
        out += ["", "## Your predictions on these games *(opinion, checked by the tool)*", ""]
        for p in pack["predictions"]:
            result = (
                "open"
                if p["status"] == "open"
                else "could not be checked"
                if p["status"] != "checked"
                else f"{'right' if p['correct'] else 'wrong'} (it did: {p['actual']})"
            )
            out.append(
                f"- {_game_name(p['game'])}: expected to {p['expect']} within {p['horizon_days']} days "
                f"({to_iso(p['made_at'])[:10]}): {result}"
            )

    out += ["", "## Where these numbers come from", "", f"- {context['attribution']}"]
    out.append(
        f"- Data as of {to_iso(context['data_as_of'])} (UTC), {context['mode']} database, "
        f"{context['games_tracked']:,} tracked games."
    )
    if run:
        out.append(
            f"- Method {run['method_version']}, windows ending {to_iso(int(run['anchor_day']))[:10]}; "
            f"{run['games_scored']:,} games had enough history to score."
        )
    out += [f"- {line}" for line in context["limitations"]]
    out.append("")
    return "\n".join(out)
