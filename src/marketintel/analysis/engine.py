"""The scoring run: load each followed game's data, compute its numbers, build the lists.

How it works
------------
1. **Load** every game that has a player-count series, plus its metadata and counters.
   With ``as_known=True`` only rows that had been ingested by ``now`` are used (the versioned
   series makes that possible). That is how a backtest avoids look-ahead: a score for last
   Tuesday may only use what the database knew last Tuesday.
2. **Choose the anchor day** ("day t"). Only complete days count, and history is fetched once a
   day, so yesterday is often not complete in the database yet. The anchor is the latest
   midnight for which most games already have the day before it (:func:`choose_anchor`).
   Every game in a run uses the same windows.
3. **Compute** the market index, each game's features, and the category lists.
4. **Store** the run: the method version and every threshold, one score row per game, the
   ranked members of each category with their explanations, and the demand per tag.

Scores are derived data. Deleting these tables loses nothing that cannot be recomputed.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from marketintel.analysis.categories import CategoryResult, classify
from marketintel.analysis.features import Features, GameInputs, StatInputs, compute_features
from marketintel.analysis.market import (
    IndexPoint,
    compute_index,
    load_top_snapshots,
    store_index,
)
from marketintel.analysis.params import MethodParams
from marketintel.analysis.tags import store_demand, tag_demand
from marketintel.analysis.unusual import assess, is_flagged
from marketintel.analysis.windows import daily_from_hours
from marketintel.db import repo
from marketintel.db.connection import transaction
from marketintel.gameplay import trust
from marketintel.gameplay.tagging import effective_tags
from marketintel.timeutil import DAY, HOUR, day_start


@dataclass(frozen=True)
class AnalysisResult:
    source: str
    computed_at: int
    anchor_day: int
    params: MethodParams
    features: list[Features]
    categories: dict[str, CategoryResult]
    engagement: dict[int, float]
    index: dict[int, IndexPoint]
    games_tracked: int
    games_with_series: int
    score_run_id: int | None  # None when the run was not stored

    @property
    def games_scored(self) -> int:
        return sum(1 for f in self.features if f.growth is not None or f.early_signal is not None)


# --------------------------------------------------------------------------- loading


def _values(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    resolution: str,
    start: int,
    end: int,
    as_known_at: int | None,
) -> dict[int, float]:
    points = repo.series_points(
        conn,
        game_id,
        source,
        "hour" if resolution == "hour" else "day",
        start=start,
        end=end,
        as_known_at=as_known_at,
    )
    return {p.bucket_start: p.players_avg for p in points if p.players_avg is not None}


def _stats(conn: sqlite3.Connection, game_id: int, source: str, now: int) -> StatInputs:
    key = (game_id, source, now)
    latest = conn.execute(
        "SELECT ingested_at, visits, favourites FROM stat_snapshots WHERE game_id = ?"
        " AND source = ? AND ingested_at <= ? AND visits IS NOT NULL"
        " ORDER BY ingested_at DESC LIMIT 1",
        key,
    ).fetchone()
    earlier = None
    if latest is not None:
        at = int(latest[0])
        earlier = conn.execute(
            "SELECT ingested_at, visits FROM stat_snapshots WHERE game_id = ? AND source = ?"
            " AND ingested_at BETWEEN ? AND ? AND visits IS NOT NULL"
            " ORDER BY ingested_at ASC LIMIT 1",
            (game_id, source, at - 8 * DAY, at - 20 * HOUR),
        ).fetchone()
    likes = conn.execute(
        "SELECT likes_percent FROM stat_snapshots WHERE game_id = ? AND source = ?"
        " AND ingested_at <= ? AND likes_percent IS NOT NULL ORDER BY ingested_at DESC LIMIT 1",
        key,
    ).fetchone()
    peak = conn.execute(
        "SELECT all_time_peak, all_time_peak_on FROM stat_snapshots WHERE game_id = ? AND source = ?"
        " AND ingested_at <= ? AND via = 'game' AND all_time_peak IS NOT NULL"
        " ORDER BY ingested_at DESC LIMIT 1",
        key,
    ).fetchone()
    votes = conn.execute(
        "SELECT likes, dislikes FROM stat_snapshots WHERE game_id = ? AND source = ?"
        " AND ingested_at <= ? AND likes IS NOT NULL AND dislikes IS NOT NULL"
        " ORDER BY ingested_at DESC LIMIT 1",
        key,
    ).fetchone()
    return StatInputs(
        votes=None if votes is None else int(votes[0]) + int(votes[1]),
        visits=None if latest is None else int(latest[1]),
        visits_at=None if latest is None else int(latest[0]),
        visits_earlier=None if earlier is None else int(earlier[1]),
        visits_earlier_at=None if earlier is None else int(earlier[0]),
        favourites=None if latest is None or latest[2] is None else int(latest[2]),
        likes_percent=None if likes is None else float(likes[0]),
        all_time_peak=None if peak is None else int(peak[0]),
        all_time_peak_on=None if peak is None or peak[1] is None else int(peak[1]),
    )


def load_inputs(
    conn: sqlite3.Connection,
    source: str,
    *,
    now: int,
    params: MethodParams,
    as_known: bool = False,
) -> list[GameInputs]:
    """Everything the method needs for each game that has a series, as of ``now``."""
    as_known_at = now if as_known else None
    start = day_start(now) - (params.history_lookback_days + 14) * DAY
    games = conn.execute(
        "SELECT s.game_id, s.first_discovered_at FROM game_sources s"
        " WHERE s.source = ? AND s.first_discovered_at <= ? AND EXISTS"
        " (SELECT 1 FROM coverage_windows c WHERE c.game_id = s.game_id AND c.source = s.source"
        "  AND c.covered_to IS NOT NULL) ORDER BY s.game_id",
        (source, now),
    ).fetchall()
    inputs: list[GameInputs] = []
    for game_id, discovered in games:
        hours = _values(conn, int(game_id), source, "hour", start, now, as_known_at)
        vendor_days = _values(conn, int(game_id), source, "day", start, now, as_known_at)
        if not hours and not vendor_days:
            continue
        meta = conn.execute(
            "SELECT created_on_roblox, updated_on_roblox FROM game_metadata WHERE game_id = ?"
            " AND source = ? AND ingested_at <= ? ORDER BY ingested_at",
            (game_id, source, now),
        ).fetchall()
        created = next((int(m[0]) for m in reversed(meta) if m[0] is not None), None)
        updates = {int(m[1]) for m in meta if m[1] is not None}
        updates |= {
            int(r[0])
            for r in conn.execute(
                "SELECT observed_at FROM change_events WHERE game_id = ? AND source = ?"
                " AND kind = 'update' AND ingested_at <= ?",
                (game_id, source, now),
            )
        }
        inputs.append(
            GameInputs(
                game_id=int(game_id),
                hours=hours,
                vendor_days=vendor_days,
                first_discovered_at=int(discovered),
                created_on_roblox=created,
                updates=sorted(updates),
                stats=_stats(conn, int(game_id), source, now),
            )
        )
    return inputs


# --------------------------------------------------------------------------- the run


def choose_anchor(inputs: Sequence[GameInputs], now: int, params: MethodParams) -> int:
    """The latest midnight for which most followed games already have the previous day.

    History is fetched once a day, so at most times of day "yesterday" is not complete in the
    database yet. Anchoring every game on today's midnight would then leave most of them without
    a recent window. Stepping back a day (at most three) keeps "only complete days count" true
    while still producing results; the run records which day it used.
    """
    today = day_start(now)
    have_day: list[set[int]] = []
    for g in inputs:
        days = set(daily_from_hours(g.hours, params.valid_day_min_hours)) | set(g.vendor_days)
        if any(today - 14 * DAY <= d < today for d in days):
            have_day.append(days)
    if not have_day:
        return today
    best, best_share = today, -1.0
    for back in range(4):
        candidate = today - back * DAY
        share = sum(1 for days in have_day if candidate - DAY in days) / len(have_day)
        if share >= params.anchor_min_fresh_share:
            return candidate
        if share > best_share:
            best, best_share = candidate, share
    return best


def bootstrap_end(conn: sqlite3.Connection, source: str, now: int, params: MethodParams) -> int:
    """End of the database's first week of collecting.

    A game first seen during that week was "new to us" only because the database was empty, so
    it does not count as a recent discovery for the Early signals category.
    """
    first_run = conn.execute(
        "SELECT MIN(started_at) FROM collection_runs WHERE source = ?", (source,)
    ).fetchone()[0]
    start = int(first_run) if first_run is not None else now
    return start + params.early_discovered_days * DAY


def score_inputs(
    inputs: Sequence[GameInputs],
    *,
    anchor: int,
    now: int,
    params: MethodParams,
    index: Mapping[int, IndexPoint],
    bootstrap_until: int,
) -> tuple[list[Features], dict[str, CategoryResult], dict[int, float]]:
    """Features and category lists for already-loaded games (no database access)."""
    features = [
        compute_features(
            g, anchor=anchor, now=now, params=params, index=index, bootstrap_until=bootstrap_until
        )
        for g in inputs
    ]
    # Is each player count believable? One sign compares a game with the others, so this runs
    # over the whole list, before the categories (which mention the result).
    features = assess(features, {g.game_id: g.hours for g in inputs}, anchor=anchor, params=params)
    categories, engagement = classify(features, params, anchor)
    return features, categories, engagement


def run_analysis(
    conn: sqlite3.Connection,
    params: MethodParams,
    source: str,
    now: int,
    *,
    as_known: bool = False,
    store: bool = True,
) -> AnalysisResult:
    """Score every followed game. ``as_known=True`` restricts the data to what was held at ``now``."""
    inputs = load_inputs(conn, source, now=now, params=params, as_known=as_known)
    anchor = choose_anchor(inputs, now, params)
    index = compute_index(
        load_top_snapshots(conn, source, until=now, as_known_at=now if as_known else None)
    )
    bootstrap_until = bootstrap_end(conn, source, now, params)
    features, categories, engagement = score_inputs(
        inputs, anchor=anchor, now=now, params=params, index=index, bootstrap_until=bootstrap_until
    )
    tracked = int(
        conn.execute(
            "SELECT COUNT(*) FROM game_sources WHERE source = ? AND first_discovered_at <= ?",
            (source, now),
        ).fetchone()[0]
    )
    result = AnalysisResult(
        source=source,
        computed_at=now,
        anchor_day=anchor,
        params=params,
        features=features,
        categories=categories,
        engagement=engagement,
        index=index,
        games_tracked=tracked,
        games_with_series=len(inputs),
        score_run_id=None,
    )
    if not store:
        return result
    return _store(conn, result)


def _store(conn: sqlite3.Connection, r: AnalysisResult) -> AnalysisResult:
    with transaction(conn):
        store_index(conn, r.source, r.index, r.computed_at)
        cur = conn.execute(
            "INSERT INTO score_runs (source, method_version, params, computed_at, anchor_day,"
            " games_tracked, games_with_series, games_scored, index_days)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                r.source,
                r.params.version,
                json.dumps(r.params.as_dict(), sort_keys=True),
                r.computed_at,
                r.anchor_day,
                r.games_tracked,
                r.games_with_series,
                r.games_scored,
                len(r.index),
            ),
        )
        run_id = int(cur.lastrowid or 0)
        conn.executemany(
            "INSERT INTO game_scores (score_run_id, game_id, basis, valid_days, recent_mean,"
            " baseline_mean, matched_share, growth, growth_relative, slope14, up_share,"
            " acceleration, slope28, early_signal, momentum, confidence, labels, components)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    f.game_id,
                    f.basis,
                    f.valid_days,
                    f.recent_mean,
                    f.baseline_mean,
                    f.matched_share,
                    f.growth,
                    f.growth_relative,
                    f.slope14,
                    f.up_share,
                    f.acceleration,
                    f.slope28,
                    f.early_signal,
                    f.momentum,
                    f.confidence,
                    json.dumps(list(f.labels)),
                    json.dumps(
                        {**f.components(), "engagement_score": r.engagement.get(f.game_id)},
                        sort_keys=True,
                    ),
                )
                for f in r.features
            ],
        )
        for result in r.categories.values():
            conn.execute(
                "INSERT INTO category_stats (score_run_id, category, eligible, listed)"
                " VALUES (?, ?, ?, ?)",
                (run_id, result.category, result.eligible, len(result.members)),
            )
            conn.executemany(
                "INSERT INTO category_members (score_run_id, category, game_id, rank, score,"
                " basis, confidence, explanation) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        m.category,
                        m.game_id,
                        m.rank,
                        m.score,
                        m.basis,
                        m.confidence,
                        json.dumps(m.explanation),
                    )
                    for m in result.members
                ],
            )
        # Demand per tag, from whichever tags apply right now (Phase 3). Kept for every run.
        # Stored both ways: with every game, and without the ones whose count is not trusted.
        aside = trust.set_aside((f.game_id for f in r.features if is_flagged(f)), trust.marks(conn))
        store_demand(
            conn,
            run_id,
            tag_demand(
                r.features,
                effective_tags(conn),
                now=r.computed_at,
                params=r.params,
                set_aside=aside,
            ),
        )
        # Per-game rows are bulky; keep them for the most recent runs only.
        conn.execute(
            "DELETE FROM game_scores WHERE score_run_id IN (SELECT score_run_id FROM score_runs"
            " WHERE source = ? ORDER BY score_run_id DESC LIMIT -1 OFFSET ?)",
            (r.source, r.params.keep_score_runs),
        )
    return AnalysisResult(**{**r.__dict__, "score_run_id": run_id})


def data_now(conn: sqlite3.Connection, source: str, wall_clock: int) -> int:
    """The moment the data is "as of".

    For live data that is the wall clock. A demo database is a recording of simulated time, so
    its "now" is the end of the recording: scoring it against today's date would find every
    series out of date.
    """
    if source != "synthetic":
        return wall_clock
    row = conn.execute(
        "SELECT MAX(COALESCE(finished_at, started_at)) FROM collection_runs WHERE source = ?",
        (source,),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else wall_clock


def latest_run(conn: sqlite3.Connection, source: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM score_runs WHERE source = ? ORDER BY score_run_id DESC LIMIT 1", (source,)
    ).fetchone()
    return row


def analysis_due(conn: sqlite3.Connection, source: str, now: int, params: MethodParams) -> bool:
    """True if scores were never computed or the last run is older than the refresh period."""
    last = latest_run(conn, source)
    return last is None or now - int(last["computed_at"]) >= params.refresh_minutes * 60


def summarise(r: AnalysisResult, names: Mapping[int, str] | None = None, top: int = 3) -> str:
    """A short text summary for the command line."""
    from marketintel.analysis.categories import TITLES
    from marketintel.timeutil import to_iso

    lines = [
        f"Scores for {r.source} (method {r.params.version}), windows ending "
        f"{to_iso(r.anchor_day)[:10]}",
        f"  games: {r.games_tracked} tracked, {r.games_with_series} with a series, "
        f"{r.games_scored} scored; market index days: {len(r.index)}",
    ]
    for key, result in r.categories.items():
        lines.append(
            f"  {TITLES[key]:<22} {len(result.members):>4} listed of {result.eligible} eligible"
        )
        for m in result.members[:top]:
            label = (names or {}).get(m.game_id, f"game {m.game_id}")
            lines.append(f"      {m.rank}. {label}  (score {m.score:.2f}, {m.confidence})")
    return "\n".join(lines)
