"""Repository: all reads and writes of collected data, as plain SQL in typed functions.

How it works
------------
* Callers wrap these functions in :func:`marketintel.db.connection.transaction`, so one provider
  response is stored atomically: all of it or none of it.
* **Games** get our own surrogate ``game_id``. :func:`resolve_game` finds a game by place id or
  universe id, creates it on first sight, and records which source discovered it and when.
* **Series are versioned** (:func:`upsert_series`):

  - a new bucket is inserted;
  - an unchanged bucket only gets ``last_confirmed_at`` bumped (no duplicate rows);
  - a changed bucket keeps the old row (``is_current = 0``) and inserts a new version.

  :func:`series_points` can then answer "what did we know at time T?", which backtests need to
  avoid look-ahead bias.
* **Metadata** is stored only when its content hash changes, so renames and updates show up as
  history instead of noise.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from marketintel.sources.base import (
    ChangeEvent,
    GameDetails,
    GameRef,
    ListSnapshot,
    Resolution,
    Series,
    SeriesPoint,
)

_EPS = 1e-6


# --------------------------------------------------------------------------- games


def resolve_game(conn: sqlite3.Connection, ref: GameRef, *, source: str, via: str, now: int) -> int:
    """Return our ``game_id`` for a provider reference, creating the game on first sight."""
    row = None
    if ref.place_id is not None:
        row = conn.execute(
            "SELECT game_id, universe_id FROM games WHERE place_id = ?", (ref.place_id,)
        ).fetchone()
    if row is None and ref.universe_id is not None:
        row = conn.execute(
            "SELECT game_id, place_id FROM games WHERE universe_id = ?", (ref.universe_id,)
        ).fetchone()

    if row is None:
        cur = conn.execute(
            "INSERT INTO games (place_id, universe_id, first_discovered_at,"
            " first_discovered_source, first_discovered_via) VALUES (?, ?, ?, ?, ?)",
            (ref.place_id, ref.universe_id, now, source, via),
        )
        game_id = int(cur.lastrowid or 0)
    else:
        game_id = int(row["game_id"])
        # Learn the other id when a provider finally tells us (e.g. /games/{id} has universe_id).
        if ref.universe_id is not None:
            conn.execute(
                "UPDATE games SET universe_id = ? WHERE game_id = ? AND universe_id IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM games WHERE universe_id = ?)",
                (ref.universe_id, game_id, ref.universe_id),
            )
        if ref.place_id is not None:
            conn.execute(
                "UPDATE games SET place_id = ? WHERE game_id = ? AND place_id IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM games WHERE place_id = ?)",
                (ref.place_id, game_id, ref.place_id),
            )

    conn.execute(
        "INSERT INTO game_sources (game_id, source, first_discovered_at, first_discovered_via,"
        " last_seen_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (game_id, source) DO UPDATE SET last_seen_at = excluded.last_seen_at",
        (game_id, source, now, via, now),
    )
    return game_id


def game_ref(conn: sqlite3.Connection, game_id: int) -> GameRef:
    row = conn.execute(
        "SELECT g.place_id, g.universe_id, m.name FROM games g"
        " LEFT JOIN game_metadata m ON m.game_id = g.game_id AND m.ingested_at ="
        "  (SELECT MAX(ingested_at) FROM game_metadata WHERE game_id = g.game_id)"
        " WHERE g.game_id = ?",
        (game_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no game {game_id}")
    return GameRef(place_id=row["place_id"], universe_id=row["universe_id"], name=row["name"])


def find_game(conn: sqlite3.Connection, any_id: int) -> int | None:
    """Look a game up by our id, place id or universe id."""
    row = conn.execute(
        "SELECT game_id FROM games WHERE game_id = ? OR place_id = ? OR universe_id = ?"
        " ORDER BY (game_id = ?) DESC LIMIT 1",
        (any_id, any_id, any_id, any_id),
    ).fetchone()
    return int(row[0]) if row else None


def set_tier(conn: sqlite3.Connection, game_id: int, tier: str, reason: str, now: int) -> bool:
    """Change a game's tier. Returns True if it actually changed."""
    cur = conn.execute(
        "UPDATE games SET tier = ?, tier_reason = ?, tier_changed_at = ?"
        " WHERE game_id = ? AND tier != ?",
        (tier, reason, now, game_id, tier),
    )
    return cur.rowcount > 0


def games_in_tier(conn: sqlite3.Connection, tier: str) -> list[int]:
    return [
        int(r[0])
        for r in conn.execute("SELECT game_id FROM games WHERE tier = ? ORDER BY game_id", (tier,))
    ]


# --------------------------------------------------------------------------- metadata


def _hash(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:32]


def record_metadata(
    conn: sqlite3.Connection, game_id: int, source: str, details: GameDetails, now: int
) -> bool:
    """Store descriptive facts if they changed since the last row. Returns True if stored."""
    content = _hash(
        details.name or details.ref.name,
        details.category,
        details.creator_name,
        details.creator_type,
        details.created_on_roblox,
        details.updated_on_roblox,
    )
    last = conn.execute(
        "SELECT content_hash FROM game_metadata WHERE game_id = ? AND source = ?"
        " ORDER BY ingested_at DESC LIMIT 1",
        (game_id, source),
    ).fetchone()
    if last is not None and last[0] == content:
        return False
    conn.execute(
        "INSERT OR REPLACE INTO game_metadata (game_id, source, ingested_at, provider_as_of, name,"
        " category, creator_name, creator_type, created_on_roblox, updated_on_roblox,"
        " tracked_since, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            game_id,
            source,
            now,
            details.as_of,
            details.name or details.ref.name,
            details.category,
            details.creator_name,
            details.creator_type,
            details.created_on_roblox,
            details.updated_on_roblox,
            details.tracked_since,
            content,
        ),
    )
    return True


def record_name(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    name: str | None,
    category: str | None,
    as_of: int | None,
    now: int,
) -> None:
    """Store the name/category seen in a list, only if we have no metadata for this game yet."""
    if name is None:
        return
    exists = conn.execute(
        "SELECT 1 FROM game_metadata WHERE game_id = ? AND source = ? LIMIT 1", (game_id, source)
    ).fetchone()
    if exists is None:
        conn.execute(
            "INSERT OR IGNORE INTO game_metadata (game_id, source, ingested_at, provider_as_of,"
            " name, category, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (game_id, source, now, as_of, name, category, _hash("list", name, category)),
        )


# --------------------------------------------------------------------------- series


@dataclass
class SeriesWriteStats:
    inserted: int = 0  # buckets we had never seen
    revised: int = 0  # buckets whose value changed (a new version was added)
    confirmed: int = 0  # buckets re-fetched with the same value (no new row)

    def __iadd__(self, other: SeriesWriteStats) -> SeriesWriteStats:
        self.inserted += other.inserted
        self.revised += other.revised
        self.confirmed += other.confirmed
        return self


def _same(a: float | int | None, b: float | int | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= _EPS


def upsert_series(
    conn: sqlite3.Connection, game_id: int, source: str, series: Series, now: int
) -> SeriesWriteStats:
    """Store a series response as versioned rows. Idempotent for unchanged data."""
    stats = SeriesWriteStats()
    if not series.points:
        return stats
    lo = min(p.bucket_start for p in series.points)
    hi = max(p.bucket_start for p in series.points)
    current = {
        int(r["bucket_start"]): r
        for r in conn.execute(
            "SELECT bucket_start, ingested_at, players_avg, players_peak, players_low"
            " FROM series_versions WHERE game_id = ? AND source = ? AND resolution = ?"
            " AND is_current = 1 AND bucket_start BETWEEN ? AND ?",
            (game_id, source, series.resolution, lo, hi),
        )
    }
    inserts: list[tuple[object, ...]] = []
    confirms: list[tuple[object, ...]] = []
    retire: list[tuple[object, ...]] = []
    key = (game_id, source, series.resolution)
    for p in series.points:
        old = current.get(p.bucket_start)
        if old is None:
            stats.inserted += 1
        elif (
            _same(old["players_avg"], p.players_avg)
            and _same(old["players_peak"], p.players_peak)
            and _same(old["players_low"], p.players_low)
        ):
            confirms.append((now, *key, p.bucket_start, old["ingested_at"]))
            stats.confirmed += 1
            continue
        elif int(old["ingested_at"]) == now:
            # Same instant, different value (two overlapping responses in one run): keep the latest.
            conn.execute(
                "DELETE FROM series_versions WHERE game_id = ? AND source = ? AND resolution = ?"
                " AND bucket_start = ? AND ingested_at = ?",
                (*key, p.bucket_start, now),
            )
            stats.revised += 1
        else:
            retire.append((*key, p.bucket_start, old["ingested_at"]))
            stats.revised += 1
        inserts.append(
            (
                *key,
                p.bucket_start,
                now,
                series.as_of,
                p.players_avg,
                p.players_peak,
                p.players_low,
                now,
            )
        )
    if retire:
        conn.executemany(
            "UPDATE series_versions SET is_current = 0 WHERE game_id = ? AND source = ?"
            " AND resolution = ? AND bucket_start = ? AND ingested_at = ?",
            retire,
        )
    if confirms:
        conn.executemany(
            "UPDATE series_versions SET last_confirmed_at = ? WHERE game_id = ? AND source = ?"
            " AND resolution = ? AND bucket_start = ? AND ingested_at = ?",
            confirms,
        )
    if inserts:
        conn.executemany(
            "INSERT INTO series_versions (game_id, source, resolution, bucket_start, ingested_at,"
            " provider_as_of, players_avg, players_peak, players_low, last_confirmed_at,"
            " is_current) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
            inserts,
        )
    return stats


def series_points(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    resolution: Resolution,
    *,
    start: int | None = None,
    end: int | None = None,
    as_known_at: int | None = None,
) -> list[SeriesPoint]:
    """A game's series, either as currently known or as it was known at ``as_known_at``."""
    lo = start if start is not None else -(2**62)
    hi = end if end is not None else 2**62
    if as_known_at is None:
        rows = conn.execute(
            "SELECT bucket_start, players_avg, players_peak, players_low FROM series_versions"
            " WHERE game_id = ? AND source = ? AND resolution = ? AND is_current = 1"
            " AND bucket_start BETWEEN ? AND ? ORDER BY bucket_start",
            (game_id, source, resolution, lo, hi),
        ).fetchall()
    else:
        # SQLite documents that with MAX(), the other selected columns come from the row that
        # holds the maximum, i.e. the latest version ingested on or before the cut-off.
        rows = conn.execute(
            "SELECT bucket_start, players_avg, players_peak, players_low, MAX(ingested_at)"
            " FROM series_versions WHERE game_id = ? AND source = ? AND resolution = ?"
            " AND ingested_at <= ? AND bucket_start BETWEEN ? AND ?"
            " GROUP BY bucket_start ORDER BY bucket_start",
            (game_id, source, resolution, as_known_at, lo, hi),
        ).fetchall()
    return [
        SeriesPoint(
            bucket_start=int(r[0]),
            players_avg=None if r[1] is None else float(r[1]),
            players_peak=None if r[2] is None else int(r[2]),
            players_low=None if r[3] is None else int(r[3]),
        )
        for r in rows
    ]


# --------------------------------------------------------------------------- coverage


@dataclass(frozen=True)
class Coverage:
    covered_from: int | None
    covered_to: int | None
    last_success_at: int | None


def get_coverage(conn: sqlite3.Connection, game_id: int, source: str, resolution: str) -> Coverage:
    row = conn.execute(
        "SELECT covered_from, covered_to, last_success_at FROM coverage_windows"
        " WHERE game_id = ? AND source = ? AND resolution = ?",
        (game_id, source, resolution),
    ).fetchone()
    if row is None:
        return Coverage(None, None, None)
    return Coverage(row[0], row[1], row[2])


def update_coverage(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    resolution: str,
    *,
    fetched_from: int,
    fetched_to: int,
    vendor_gaps: int | None,
    now: int,
) -> None:
    """Extend the covered period after a successful fetch of ``[fetched_from, fetched_to]``."""
    conn.execute(
        "INSERT INTO coverage_windows (game_id, source, resolution, covered_from, covered_to,"
        " last_success_at, last_attempt_at, last_vendor_gaps) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (game_id, source, resolution) DO UPDATE SET"
        "  covered_from = MIN(COALESCE(covered_from, excluded.covered_from), excluded.covered_from),"
        "  covered_to = MAX(COALESCE(covered_to, excluded.covered_to), excluded.covered_to),"
        "  last_success_at = excluded.last_success_at,"
        "  last_attempt_at = excluded.last_attempt_at,"
        "  last_vendor_gaps = excluded.last_vendor_gaps",
        (game_id, source, resolution, fetched_from, fetched_to, now, now, vendor_gaps),
    )


def mark_coverage_attempt(
    conn: sqlite3.Connection, game_id: int, source: str, resolution: str, now: int
) -> None:
    conn.execute(
        "INSERT INTO coverage_windows (game_id, source, resolution, last_attempt_at)"
        " VALUES (?, ?, ?, ?) ON CONFLICT (game_id, source, resolution)"
        " DO UPDATE SET last_attempt_at = excluded.last_attempt_at",
        (game_id, source, resolution, now),
    )


def games_needing_history(
    conn: sqlite3.Connection, tier: str, source: str, resolution: str, *, not_tried_since: int
) -> list[int]:
    """Games in ``tier`` whose series was never fetched, or last tried at/before the cut-off.

    "Tried" includes a 404, so a game the provider doesn't know is asked about once per refresh
    period, not on every run.
    """
    rows = conn.execute(
        "SELECT g.game_id FROM games g LEFT JOIN coverage_windows c ON c.game_id = g.game_id"
        " AND c.source = ? AND c.resolution = ?"
        " WHERE g.tier = ? AND (c.last_attempt_at IS NULL OR c.last_attempt_at <= ?)"
        " ORDER BY g.game_id",
        (source, resolution, tier, not_tried_since),
    ).fetchall()
    return [int(r[0]) for r in rows]


def record_gap(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    resolution: str,
    gap_from: int,
    gap_to: int,
    reason: str,
    now: int,
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO coverage_gaps (game_id, source, resolution, gap_from, gap_to,"
        " reason, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (game_id, source, resolution, gap_from, gap_to, reason, now),
    )


# --------------------------------------------------------------------------- snapshots & lists


def record_details_snapshot(
    conn: sqlite3.Connection, game_id: int, source: str, d: GameDetails, now: int
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO stat_snapshots (game_id, source, ingested_at, provider_as_of, via,"
        " players_now, visits, favourites, likes, dislikes, likes_percent, all_time_peak,"
        " all_time_peak_on) VALUES (?, ?, ?, ?, 'game', ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            game_id,
            source,
            now,
            d.as_of,
            d.players_now,
            d.visits,
            d.favourites,
            d.likes,
            d.dislikes,
            d.likes_percent,
            d.all_time_peak,
            d.all_time_peak_on,
        ),
    )


def record_list(
    conn: sqlite3.Connection,
    snapshot: ListSnapshot,
    *,
    source: str,
    run_id: int | None,
    now: int,
) -> list[int | None]:
    """Store a list snapshot (positions plus any stats it carries). Returns game ids by position."""
    via = f"list:{snapshot.list_kind}"
    ids: list[int | None] = []
    for e in snapshot.entries:
        game_id: int | None = None
        if e.game is not None:
            game_id = resolve_game(conn, e.game, source=source, via=via, now=now)
            record_name(conn, game_id, source, e.game.name, e.category, snapshot.as_of, now)
            if any(v is not None for v in (e.players, e.visits, e.favourites, e.likes_percent)):
                conn.execute(
                    "INSERT OR IGNORE INTO stat_snapshots (game_id, source, ingested_at,"
                    " provider_as_of, via, players_now, visits, favourites, likes_percent)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        game_id,
                        source,
                        now,
                        snapshot.as_of,
                        via,
                        e.players,
                        e.visits,
                        e.favourites,
                        e.likes_percent,
                    ),
                )
        conn.execute(
            "INSERT OR IGNORE INTO list_observations (run_id, source, list_kind, ingested_at,"
            " provider_as_of, position, game_id, players, extra) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                source,
                snapshot.list_kind,
                now,
                snapshot.as_of,
                e.position,
                game_id,
                e.players,
                json.dumps(e.extra, sort_keys=True) if e.extra else None,
            ),
        )
        ids.append(game_id)
    return ids


def record_changes(
    conn: sqlite3.Connection, game_id: int, source: str, events: list[ChangeEvent], now: int
) -> int:
    n = 0
    for ev in events:
        cur = conn.execute(
            "INSERT OR IGNORE INTO change_events (game_id, source, kind, observed_at, ingested_at,"
            " detail) VALUES (?, ?, ?, ?, ?, ?)",
            (game_id, source, ev.kind, ev.observed_at, now, ev.detail),
        )
        n += cur.rowcount
    return n


# --------------------------------------------------------------------------- runs & fetch log


def start_run(conn: sqlite3.Connection, job: str, source: str, now: int) -> int:
    cur = conn.execute(
        "INSERT INTO collection_runs (job, source, started_at, status) VALUES (?, ?, ?, 'running')",
        (job, source, now),
    )
    return int(cur.lastrowid or 0)


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    requests_used: int,
    errors: int,
    note: str | None,
    now: int,
) -> None:
    conn.execute(
        "UPDATE collection_runs SET status = ?, finished_at = ?, requests_used = ?, errors = ?,"
        " note = ? WHERE run_id = ?",
        (status, now, requests_used, errors, note, run_id),
    )


def last_successful_run(conn: sqlite3.Connection, job: str, source: str) -> int | None:
    row = conn.execute(
        "SELECT MAX(started_at) FROM collection_runs WHERE job = ? AND source = ?"
        " AND status IN ('ok', 'partial')",
        (job, source),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def log_fetch(
    conn: sqlite3.Connection,
    *,
    run_id: int | None,
    source: str,
    endpoint: str,
    params: dict[str, object],
    requested_at: int,
    attempt: int,
    http_status: int | None,
    ok: bool,
    error: str | None,
    duration_ms: int | None,
    ratelimit_remaining: int | None,
) -> None:
    conn.execute(
        "INSERT INTO fetch_log (run_id, source, endpoint, params, requested_at, attempt,"
        " http_status, ok, error, duration_ms, ratelimit_remaining)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            source,
            endpoint,
            json.dumps(params, sort_keys=True, default=str),
            requested_at,
            attempt,
            http_status,
            1 if ok else 0,
            error,
            duration_ms,
            ratelimit_remaining,
        ),
    )


# --------------------------------------------------------------------------- watchlists


def watch(
    conn: sqlite3.Connection,
    game_id: int,
    now: int,
    *,
    list_name: str = "default",
    note: str | None = None,
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO watchlists (name, created_at) VALUES (?, ?)", (list_name, now)
    )
    list_id = conn.execute(
        "SELECT list_id FROM watchlists WHERE name = ?", (list_name,)
    ).fetchone()[0]
    conn.execute(
        "INSERT OR IGNORE INTO watchlist_items (list_id, game_id, added_at, note) VALUES (?, ?, ?, ?)",
        (list_id, game_id, now, note),
    )


def unwatch(conn: sqlite3.Connection, game_id: int, *, list_name: str = "default") -> bool:
    cur = conn.execute(
        "DELETE FROM watchlist_items WHERE game_id = ? AND list_id ="
        " (SELECT list_id FROM watchlists WHERE name = ?)",
        (game_id, list_name),
    )
    return cur.rowcount > 0


def watched_game_ids(conn: sqlite3.Connection) -> set[int]:
    return {int(r[0]) for r in conn.execute("SELECT DISTINCT game_id FROM watchlist_items")}


# --------------------------------------------------------------------------- key-value metadata


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM db_meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO db_meta (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
