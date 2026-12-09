"""Read queries behind the API: plain SQL in, plain dictionaries out.

How it works
------------
* Every function takes an open connection and returns dictionaries shaped like the models in
  ``api/schemas.py``. Keeping the SQL here (and not inside the route functions) means the same
  queries can be tested without starting a web server.
* Scores always come from the **latest score run** for the source.
* Nothing here writes, except :func:`set_watch` / :func:`remove_watch`: the watchlist is the
  owner's own list, not collected data.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from marketintel.analysis import unusual
from marketintel.analysis.categories import CATEGORIES, TITLES, rules
from marketintel.analysis.daily import daily_values
from marketintel.analysis.engine import latest_run
from marketintel.analysis.params import MethodParams
from marketintel.db import repo
from marketintel.gameplay import journal, notes, tagging, trust
from marketintel.gameplay.taxonomy import Taxonomy
from marketintel.timeutil import DAY, day_start

# The newest known name / genre of a game (metadata rows are versioned).
_NAME = (
    "(SELECT x.name FROM game_metadata x WHERE x.game_id = g.game_id AND x.name IS NOT NULL"
    " ORDER BY x.ingested_at DESC LIMIT 1)"
)
_GENRE = (
    "(SELECT x.category FROM game_metadata x WHERE x.game_id = g.game_id"
    " AND x.category IS NOT NULL ORDER BY x.ingested_at DESC LIMIT 1)"
)

ATTRIBUTION = {
    "synthetic": "Synthetic demo data. Every game here is fictional.",
    "ccucheck": "Player-count data from CCUCheck (ccucheck.com). Private research use.",
    "bloxscout": "Player-count data from BloxScout (bloxscout.net). Private research use.",
}

_COMMON_LIMITATIONS = [
    "Rankings cover tracked games only. Nothing can be said about games this tool never saw.",
    "Player counts are not revenue, retention or daily users.",
    "Every category and threshold is a hypothesis. None has been validated on real games yet.",
]
_VENDOR_LIMITATIONS = [
    "The provider hides games for 14 days after it finds them, so 'early' means early within "
    "what it shows.",
]
_SOURCE_LIMITATIONS: dict[str, list[str]] = {}


def limitations(source: str) -> list[str]:
    """The standing caveats shown with every screen, including the ones of this data source."""
    return [*_COMMON_LIMITATIONS, *_SOURCE_LIMITATIONS.get(source, _VENDOR_LIMITATIONS)]


def _ref(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "game_id": int(row["game_id"]),
        "place_id": row["place_id"],
        "name": row["name"],
        "genre": row["genre"],
        "tier": row["tier"],
    }


def _run(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        key: row[key]
        for key in (
            "score_run_id",
            "method_version",
            "computed_at",
            "anchor_day",
            "games_tracked",
            "games_with_series",
            "games_scored",
            "index_days",
        )
    }


def _run_params(run: sqlite3.Row | None, fallback: MethodParams) -> MethodParams:
    """The thresholds the latest run actually used (they may differ from today's settings)."""
    if run is None:
        return fallback
    try:
        return MethodParams.from_mapping(json.loads(str(run["params"])))
    except ValueError:  # the run was made by a version with settings this code no longer has
        return fallback


# --------------------------------------------------------------------------- meta & categories


def category_summaries(
    conn: sqlite3.Connection, run: sqlite3.Row | None, params: MethodParams
) -> list[dict[str, Any]]:
    counts: dict[str, tuple[int, int]] = {}
    if run is not None:
        counts = {
            str(r["category"]): (int(r["eligible"]), int(r["listed"]))
            for r in conn.execute(
                "SELECT category, eligible, listed FROM category_stats WHERE score_run_id = ?",
                (run["score_run_id"],),
            )
        }
    text = rules(_run_params(run, params))
    return [
        {
            "key": key,
            "title": TITLES[key],
            "rule": text[key],
            "eligible": counts.get(key, (0, 0))[0],
            "listed": counts.get(key, (0, 0))[1],
        }
        for key in CATEGORIES
    ]


def meta(
    conn: sqlite3.Connection, source: str, mode: str, now: int, params: MethodParams
) -> dict[str, Any]:
    run = latest_run(conn, source)
    tracked = conn.execute(
        "SELECT COUNT(*) FROM game_sources WHERE source = ?", (source,)
    ).fetchone()[0]
    return {
        "mode": mode,
        "source": source,
        "is_demo": mode == "demo",
        "data_as_of": now,
        "games_tracked": int(tracked),
        "score_run": _run(run),
        "categories": category_summaries(conn, run, params),
        "attribution": ATTRIBUTION.get(source, source),
        "limitations": limitations(source),
    }


def _spark(
    conn: sqlite3.Connection, game_id: int, source: str, anchor: int, params: MethodParams
) -> list[float | None]:
    _, days = daily_values(conn, game_id, source, anchor - 14 * DAY, anchor, params)
    return [days.get(anchor - i * DAY) for i in range(14, 0, -1)]


def category(
    conn: sqlite3.Connection,
    source: str,
    key: str,
    params: MethodParams,
    *,
    limit: int = 50,
    offset: int = 0,
    with_spark: bool = True,
) -> dict[str, Any]:
    run = latest_run(conn, source)
    summary = next(s for s in category_summaries(conn, run, params) if s["key"] == key)
    members: list[dict[str, Any]] = []
    if run is not None:
        rows = conn.execute(
            "SELECT m.rank, m.score, m.basis, m.confidence, m.explanation, g.game_id, g.place_id,"
            f" g.tier, {_NAME} AS name, {_GENRE} AS genre, s.recent_mean, s.growth,"
            " s.growth_relative, s.slope14, s.early_signal, s.matched_share, s.labels"
            " FROM category_members m JOIN games g ON g.game_id = m.game_id"
            " LEFT JOIN game_scores s ON s.score_run_id = m.score_run_id AND s.game_id = m.game_id"
            " WHERE m.score_run_id = ? AND m.category = ? ORDER BY m.rank LIMIT ? OFFSET ?",
            (run["score_run_id"], key, limit, offset),
        ).fetchall()
        marks = trust.marks(conn)
        for r in rows:
            members.append(
                {
                    "rank": r["rank"],
                    "score": r["score"],
                    "game": _ref(r),
                    "basis": r["basis"],
                    "confidence": r["confidence"],
                    "labels": _labels(r["labels"], marks.get(int(r["game_id"]))),
                    "recent_mean": r["recent_mean"],
                    "growth": r["growth"],
                    "growth_relative": r["growth_relative"],
                    "slope14": r["slope14"],
                    "early_signal": r["early_signal"],
                    "matched_share": r["matched_share"],
                    "spark": _spark(conn, int(r["game_id"]), source, int(run["anchor_day"]), params)
                    if with_spark
                    else [],
                    "explanation": json.loads(r["explanation"]),
                }
            )
    return {
        **summary,
        "tracked": int(run["games_tracked"]) if run is not None else 0,
        "members": members,
    }


def market_index(conn: sqlite3.Connection, source: str) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT day, index_value, link, segment, panel_games FROM market_index"
            " WHERE source = ? ORDER BY day",
            (source,),
        )
    ]


def overview(
    conn: sqlite3.Connection, source: str, mode: str, now: int, params: MethodParams
) -> dict[str, Any]:
    return {
        "meta": meta(conn, source, mode, now, params),
        "categories": [category(conn, source, key, params, limit=5) for key in CATEGORIES],
        "market_index": market_index(conn, source),
    }


# --------------------------------------------------------------------------- games


def _categories_by_game(conn: sqlite3.Connection, run_id: int | None) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    if run_id is not None:
        for game_id, key in conn.execute(
            "SELECT game_id, category FROM category_members WHERE score_run_id = ?", (run_id,)
        ):
            out.setdefault(int(game_id), []).append(str(key))
    return out


_SORTS = {
    "players": "s.recent_mean",
    "growth": "s.growth",
    "trend": "s.slope14",
    "momentum": "s.momentum",
    "name": "name",
}


def _labels(raw: str | None, mark: trust.CountMark | None) -> list[str]:
    """A score's stored labels as the owner should see them (their count mark applied)."""
    return trust.shown_labels(json.loads(raw) if raw else [], mark.mark if mark else None)


def count_trust(score: dict[str, Any] | None, mark: trust.CountMark | None) -> dict[str, Any]:
    """Is this game's player count believable? The method's signs and the owner's own mark.

    ``score`` is the game's stored score with its labels exactly as the method wrote them.
    """
    c: dict[str, Any] = score["components"] if score else {}
    signs = [str(s) for s in c.get("count_signs") or []]
    flagged = bool(score) and unusual.LABEL in (score or {}).get("labels", [])
    return {
        "flagged": flagged,
        "signs": signs,
        "reasons": unusual.reasons_from(c),
        "swing_ratio": c.get("swing_ratio"),
        "swing_days": int(c.get("swing_days") or 0),
        "session_minutes": c.get("session_minutes"),
        "mark": mark.mark if mark else None,
        "note": mark.note if mark else "",
        "marked_at": mark.marked_at if mark else None,
        "set_aside": trust.is_set_aside(flagged, mark.mark if mark else None),
    }


def games(
    conn: sqlite3.Connection,
    source: str,
    *,
    q: str = "",
    sort: str = "players",
    descending: bool = True,
    only_ids: list[int] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Browse or search tracked games with their latest scores."""
    run = latest_run(conn, source)
    run_id = int(run["score_run_id"]) if run is not None else None
    where = ["gs.source = ?"]
    args: list[Any] = [source]
    text = q.strip()
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append(f"({_NAME} LIKE ? ESCAPE '\\' OR g.place_id = ? OR g.game_id = ?)")
        number = int(text) if text.isdigit() else -1
        args += [f"%{escaped}%", number, number]
    if only_ids is not None:
        if not only_ids:
            return {"total": 0, "items": []}
        where.append(f"g.game_id IN ({','.join('?' * len(only_ids))})")
        args += only_ids
    base = (
        " FROM games g JOIN game_sources gs ON gs.game_id = g.game_id"
        " LEFT JOIN game_scores s ON s.game_id = g.game_id AND s.score_run_id = ?"
        f" WHERE {' AND '.join(where)}"
    )
    total = conn.execute(f"SELECT COUNT(*) {base}", (run_id, *args)).fetchone()[0]
    column = _SORTS.get(sort, _SORTS["players"])
    direction = "DESC" if descending else "ASC"
    rows = conn.execute(
        f"SELECT g.game_id, g.place_id, g.tier, {_NAME} AS name, {_GENRE} AS genre,"
        " s.recent_mean, s.growth, s.slope14, s.momentum, s.confidence, s.labels,"
        " EXISTS (SELECT 1 FROM watchlist_items w WHERE w.game_id = g.game_id) AS watched"
        f" {base} ORDER BY {column} IS NULL, {column} {direction}, g.game_id LIMIT ? OFFSET ?",
        (run_id, *args, limit, offset),
    ).fetchall()
    member_of = _categories_by_game(conn, run_id)
    marks = trust.marks(conn)
    return {
        "total": int(total),
        "items": [
            {
                "game": _ref(r),
                "recent_mean": r["recent_mean"],
                "growth": r["growth"],
                "slope14": r["slope14"],
                "momentum": r["momentum"],
                "confidence": r["confidence"],
                "labels": _labels(r["labels"], marks.get(int(r["game_id"]))),
                "categories": member_of.get(int(r["game_id"]), []),
                "watched": bool(r["watched"]),
            }
            for r in rows
        ],
    }


def game_detail(
    conn: sqlite3.Connection, source: str, game_id: int, taxonomy: Taxonomy, params: MethodParams
) -> dict[str, Any] | None:
    g = conn.execute(
        f"SELECT g.*, {_NAME} AS name, {_GENRE} AS genre FROM games g WHERE g.game_id = ?",
        (game_id,),
    ).fetchone()
    if g is None:
        return None
    meta_row = conn.execute(
        "SELECT creator_name, creator_type, created_on_roblox, updated_on_roblox"
        " FROM game_metadata WHERE game_id = ? AND source = ? AND created_on_roblox IS NOT NULL"
        " ORDER BY ingested_at DESC LIMIT 1",
        (game_id, source),
    ).fetchone()
    # Not every snapshot carries every counter (a chart entry has players but no visits), so
    # each value is taken from the newest snapshot that has it.
    latest = conn.execute(
        "SELECT ingested_at, visits, favourites FROM stat_snapshots WHERE game_id = ?"
        " AND source = ? AND visits IS NOT NULL ORDER BY ingested_at DESC LIMIT 1",
        (game_id, source),
    ).fetchone()
    players = conn.execute(
        "SELECT players_now FROM stat_snapshots WHERE game_id = ? AND source = ?"
        " AND players_now IS NOT NULL ORDER BY ingested_at DESC LIMIT 1",
        (game_id, source),
    ).fetchone()
    likes = conn.execute(
        "SELECT likes_percent FROM stat_snapshots WHERE game_id = ? AND source = ?"
        " AND likes_percent IS NOT NULL ORDER BY ingested_at DESC LIMIT 1",
        (game_id, source),
    ).fetchone()
    peak = conn.execute(
        "SELECT all_time_peak, all_time_peak_on FROM stat_snapshots WHERE game_id = ?"
        " AND source = ? AND via = 'game' AND all_time_peak IS NOT NULL"
        " ORDER BY ingested_at DESC LIMIT 1",
        (game_id, source),
    ).fetchone()
    run = latest_run(conn, source)
    score = None
    memberships: list[dict[str, Any]] = []
    if run is not None:
        s = conn.execute(
            "SELECT basis, valid_days, confidence, labels, components FROM game_scores"
            " WHERE score_run_id = ? AND game_id = ?",
            (run["score_run_id"], game_id),
        ).fetchone()
        if s is not None:
            score = {
                "basis": s["basis"],
                "valid_days": s["valid_days"],
                "confidence": s["confidence"],
                "labels": json.loads(s["labels"]),
                "components": json.loads(s["components"]),
            }
        memberships = [
            {
                "category": m["category"],
                "title": TITLES.get(str(m["category"]), str(m["category"])),
                "rank": m["rank"],
                "listed": m["listed"],
                "score": m["score"],
                "explanation": json.loads(m["explanation"]),
            }
            for m in conn.execute(
                "SELECT m.category, m.rank, m.score, m.explanation, c.listed"
                " FROM category_members m JOIN category_stats c"
                " ON c.score_run_id = m.score_run_id AND c.category = m.category"
                " WHERE m.score_run_id = ? AND m.game_id = ?",
                (run["score_run_id"], game_id),
            )
        ]
    watch = conn.execute(
        "SELECT added_at, note FROM watchlist_items WHERE game_id = ? ORDER BY added_at LIMIT 1",
        (game_id,),
    ).fetchone()
    mark = trust.get_mark(conn, game_id)
    count = count_trust(score, mark)  # reads the labels as the method wrote them
    if score is not None:
        score = {
            **score,
            "labels": trust.shown_labels(score["labels"], mark.mark if mark else None),
        }
    planted = conn.execute(
        "SELECT pattern FROM synthetic_truth WHERE place_id = ?", (g["place_id"],)
    ).fetchone()
    return {
        "game": _ref(g),
        "universe_id": g["universe_id"],
        "creator_name": meta_row["creator_name"] if meta_row else None,
        "creator_type": meta_row["creator_type"] if meta_row else None,
        "created_on_roblox": meta_row["created_on_roblox"] if meta_row else None,
        "updated_on_roblox": meta_row["updated_on_roblox"] if meta_row else None,
        "first_discovered_at": g["first_discovered_at"],
        "first_discovered_via": g["first_discovered_via"],
        "tier_reason": g["tier_reason"],
        "stats": {
            "as_of": latest["ingested_at"] if latest else None,
            "players_now": players[0] if players else None,
            "visits": latest["visits"] if latest else None,
            "favourites": latest["favourites"] if latest else None,
            "likes_percent": likes[0] if likes else None,
            "all_time_peak": peak[0] if peak else None,
            "all_time_peak_on": peak[1] if peak else None,
        },
        "score": score,
        "count": count,
        "memberships": memberships,
        "watch": {"added_at": watch["added_at"], "note": watch["note"]} if watch else None,
        "planted_pattern": planted[0] if planted else None,
        "tags": tagging.game_tags(conn, taxonomy, game_id),
        "notes": notes.list_sessions(conn, game_id),
        "predictions": journal.list_predictions(conn, source, params, game_id=game_id),
    }


def series(
    conn: sqlite3.Connection,
    source: str,
    game_id: int,
    resolution: str,
    days: int,
    now: int,
    params: MethodParams,
) -> dict[str, Any]:
    end = now
    start = day_start(now) - days * DAY
    if resolution == "hour":
        points = [
            {
                "t": p.bucket_start,
                "players": p.players_avg,
                "peak": p.players_peak,
                "low": p.players_low,
            }
            for p in repo.series_points(conn, game_id, source, "hour", start=start, end=end)
            if p.players_avg is not None
        ]
        basis = "hour"
    else:
        basis, values = daily_values(conn, game_id, source, start, day_start(now), params)
        points = [
            {"t": d, "players": v, "peak": None, "low": None} for d, v in sorted(values.items())
        ]
    return {
        "game_id": game_id,
        "resolution": resolution,
        "basis": basis,
        "source": source,
        "start": start,
        "end": end,
        "points": points,
    }


def compare(
    conn: sqlite3.Connection,
    source: str,
    game_ids: list[int],
    days: int,
    now: int,
    params: MethodParams,
) -> dict[str, Any]:
    end = day_start(now)
    axis = [end - i * DAY for i in range(days, 0, -1)]
    rows = {r["game"]["game_id"]: r for r in games(conn, source, only_ids=game_ids)["items"]}
    out = []
    for game_id in game_ids:
        row = rows.get(game_id)
        if row is None:
            continue
        basis, values = daily_values(conn, game_id, source, axis[0], end, params)
        out.append(
            {
                "game": row["game"],
                "basis": basis,
                "values": [values.get(d) for d in axis],
                "recent_mean": row["recent_mean"],
                "growth": row["growth"],
                "slope14": row["slope14"],
                "labels": row["labels"],
            }
        )
    return {"days": axis, "games": out}


# --------------------------------------------------------------------------- watchlist


def watchlist(conn: sqlite3.Connection, source: str) -> list[dict[str, Any]]:
    items = conn.execute(
        "SELECT game_id, MIN(added_at) AS added_at, MAX(note) AS note FROM watchlist_items"
        " GROUP BY game_id ORDER BY added_at"
    ).fetchall()
    rows = {
        r["game"]["game_id"]: r
        for r in games(conn, source, only_ids=[int(i["game_id"]) for i in items], limit=500)[
            "items"
        ]
    }
    return [
        {"row": rows[int(i["game_id"])], "added_at": i["added_at"], "note": i["note"]}
        for i in items
        if int(i["game_id"]) in rows
    ]


def set_watch(conn: sqlite3.Connection, game_id: int, note: str | None, now: int) -> None:
    """Add a game to the watchlist (or change its note). Watched games are always followed hourly."""
    repo.watch(conn, game_id, now, note=note)
    conn.execute("UPDATE watchlist_items SET note = ? WHERE game_id = ?", (note, game_id))
    repo.set_tier(conn, game_id, "hot", "watchlist", now)


def remove_watch(conn: sqlite3.Connection, game_id: int) -> bool:
    return repo.unwatch(conn, game_id)


# --------------------------------------------------------------------------- exports


def export_header(source: str, mode: str, now: int, run: sqlite3.Row | None) -> list[str]:
    """Lines that go at the top of every export: where the numbers came from and how firm they are."""
    from marketintel.timeutil import to_iso

    lines = [
        f"Source: {ATTRIBUTION.get(source, source)}",
        f"Exported: {to_iso(now)} (UTC). Data mode: {mode}.",
    ]
    if run is not None:
        lines.append(
            f"Method {run['method_version']}, windows ending {to_iso(int(run['anchor_day']))[:10]}. "
            "Categories and scores are hypotheses, among tracked games only."
        )
    return lines


# --------------------------------------------------------------------------- Phase 3: gameplay


def taxonomy_tree(taxonomy: Taxonomy) -> dict[str, Any]:
    return {
        "version": taxonomy.version,
        "facets": [
            {
                "key": key,
                "title": title,
                "terms": [
                    {"term": t.key, "label": t.label, "description": t.description, "facet": key}
                    for t in taxonomy.terms.values()
                    if t.facet == key
                ],
            }
            for key, title in taxonomy.facets.items()
        ],
    }


def _demand_row(row: sqlite3.Row, taxonomy: Taxonomy) -> dict[str, Any]:
    term = taxonomy.terms[str(row["term"])]
    out = {k: row[k] for k in row.keys() if k != "score_run_id"}  # noqa: SIM118 (sqlite3.Row)
    out.update(label=term.label, facet=term.facet, facet_title=taxonomy.facets[term.facet])
    return out


def tag_demand(conn: sqlite3.Connection, source: str, taxonomy: Taxonomy) -> list[dict[str, Any]]:
    """Demand per tag from the latest score run, biggest by players first."""
    run = latest_run(conn, source)
    if run is None:
        return []
    rows = conn.execute(
        "SELECT * FROM tag_demand WHERE score_run_id = ? ORDER BY players IS NULL, players DESC, term",
        (run["score_run_id"],),
    ).fetchall()
    return [_demand_row(r, taxonomy) for r in rows if str(r["term"]) in taxonomy]


def tag_detail(
    conn: sqlite3.Connection, source: str, taxonomy: Taxonomy, term: str, params: MethodParams
) -> dict[str, Any]:
    """One tag: its demand now, how that has moved over past score runs, and its games."""
    info = taxonomy.terms[term]
    run = latest_run(conn, source)
    demand = None
    if run is not None:
        row = conn.execute(
            "SELECT * FROM tag_demand WHERE score_run_id = ? AND term = ?",
            (run["score_run_id"], term),
        ).fetchone()
        demand = _demand_row(row, taxonomy) if row is not None else None
    # One point per day: scores may be recomputed several times a day, and only the last counts.
    per_day: dict[int, dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT r.computed_at, d.games, d.players, d.growth FROM tag_demand d"
        " JOIN score_runs r ON r.score_run_id = d.score_run_id"
        " WHERE r.source = ? AND d.term = ? ORDER BY r.computed_at, r.score_run_id",
        (source, term),
    ):
        per_day[int(r["computed_at"]) // DAY] = dict(r)
    history = list(per_day.values())
    game_ids = sorted(
        g for g, terms in tagging.effective_tags(conn, taxonomy).items() if term in terms
    )
    return {
        "term": term,
        "label": info.label,
        "description": info.description,
        "facet_title": taxonomy.facets[info.facet],
        "min_games": params.tag_min_games,
        "demand": demand,
        "history": history,
        "games": games(conn, source, only_ids=game_ids, limit=200)["items"],
    }


def tag_proposals(
    conn: sqlite3.Connection, source: str, taxonomy: Taxonomy
) -> list[dict[str, Any]]:
    waiting = tagging.proposals(conn, taxonomy)
    rows = {
        r["game"]["game_id"]: r["game"]
        for r in games(conn, source, only_ids=sorted({p["game_id"] for p in waiting}), limit=200)[
            "items"
        ]
    }
    return [{**p, "game": rows[p["game_id"]]} for p in waiting if p["game_id"] in rows]


def journal_page(conn: sqlite3.Connection, source: str, params: MethodParams) -> dict[str, Any]:
    predictions = journal.list_predictions(conn, source, params)
    return {
        "horizons": list(journal.HORIZONS),
        "grow_ratio": params.journal_grow_ratio,
        "fall_ratio": params.journal_fall_ratio,
        "summary": journal.summary(predictions),
        "predictions": predictions,
    }
