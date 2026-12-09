"""Adapter for the CCUCheck REST API (https://ccucheck.com/docs, OpenAPI at /api/v1/openapi.json).

How it works
------------
Each method makes one documented API call through :class:`~marketintel.http.client.ApiClient`
and converts the JSON into the neutral types from ``sources/base.py``. Rules:

* CCUCheck sends ids as **strings**; we convert them to ints.
* Every response is ``{data, link, as_of}``; ``as_of`` is when CCUCheck read the numbers.
* A missing or null field becomes ``None``, never 0.
* The *shape* is checked: if ``data`` isn't the list or object the contract promises, we raise
  ``BadResponseError`` instead of storing garbage.

The same adapter also serves the synthetic demo. ``demo/fake_vendor.py`` answers with
CCUCheck-shaped JSON, and we tag those rows with source ``synthetic``. The parsing code is
therefore exercised constantly without touching real data.
"""

from __future__ import annotations

from typing import Any

from marketintel.http.client import ApiClient
from marketintel.sources.base import (
    BadResponseError,
    ChangeEvent,
    Direction,
    GameDetails,
    GameRef,
    ListEntry,
    ListSnapshot,
    Period,
    Resolution,
    Series,
    SeriesPoint,
)
from marketintel.timeutil import parse_iso

_EXTRA_CHART_FIELDS = ("yesterday", "week_ago", "best", "days_in_chart", "status", "hidden")
_EXTRA_MOVER_FIELDS = ("previous_average", "recent_average", "change_percent")


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _opt_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value != "" else None


def _ref(obj: dict[str, Any]) -> GameRef | None:
    place = _opt_int(obj.get("place_id"))
    universe = _opt_int(obj.get("universe_id"))
    if place is None and universe is None:
        return None
    return GameRef(place_id=place, universe_id=universe, name=_opt_str(obj.get("name")))


def _envelope(payload: Any, kind: type) -> tuple[Any, int | None]:
    if not isinstance(payload, dict) or "data" not in payload:
        raise BadResponseError("response is not a {data, ...} envelope")
    data = payload["data"]
    if not isinstance(data, kind):
        raise BadResponseError(f"'data' should be a {kind.__name__}, got {type(data).__name__}")
    return data, parse_iso(payload.get("as_of"))


def _summary_entry(item: Any, position: int, extra_fields: tuple[str, ...] = ()) -> ListEntry:
    if not isinstance(item, dict):
        raise BadResponseError("list item is not an object")
    return ListEntry(
        position=_opt_int(item.get("rank")) or position,
        game=_ref(item),
        players=_opt_int(item.get("players_now")),
        visits=_opt_int(item.get("visits")),
        favourites=_opt_int(item.get("favourites")),
        likes_percent=_opt_float(item.get("likes_percent")),
        category=_opt_str(item.get("category")),
        extra={k: item[k] for k in extra_fields if item.get(k) is not None},
    )


def _changed_at(value: Any) -> int | None:
    n = _opt_int(value)
    if n is None:
        return parse_iso(value) if isinstance(value, str) else None
    return n // 1000 if n > 100_000_000_000 else n  # accept seconds or milliseconds


class CCUCheckSource:
    """CCUCheck API adapter. ``name`` is the source tag stored with every row."""

    def __init__(self, client: ApiClient, *, name: str = "ccucheck") -> None:
        self.client = client
        self.name = name

    def _get(self, path: str, params: dict[str, Any], priority: str, run_id: int | None) -> Any:
        return self.client.get_json(path, params, priority=priority, run_id=run_id)

    # -- lists ---------------------------------------------------------------------------

    def charts(self, *, limit: int, run_id: int | None = None) -> list[ListSnapshot]:
        data, as_of = _envelope(self._get("/charts", {"limit": limit}, "lists", run_id), list)
        out: list[ListSnapshot] = []
        for chart in data:
            if not isinstance(chart, dict) or not isinstance(chart.get("entries"), list):
                raise BadResponseError("chart object without entries")
            entries: list[ListEntry] = []
            for i, e in enumerate(chart["entries"], start=1):
                if not isinstance(e, dict):
                    raise BadResponseError("chart entry is not an object")
                game = e.get("game")
                extra = {k: e[k] for k in _EXTRA_CHART_FIELDS if e.get(k) is not None}
                entries.append(
                    ListEntry(
                        position=_opt_int(e.get("rank")) or i,
                        game=_ref(game) if isinstance(game, dict) else None,
                        players=_opt_int(e.get("players")),
                        extra=extra,
                    )
                )
            key = _opt_str(chart.get("key")) or "unknown"
            out.append(ListSnapshot(list_kind=f"chart:{key}", as_of=as_of, entries=tuple(entries)))
        return out

    def top(self, *, offset: int, limit: int, run_id: int | None = None) -> ListSnapshot:
        data, as_of = _envelope(
            self._get("/top", {"offset": offset, "limit": limit}, "lists", run_id), list
        )
        entries = tuple(_summary_entry(it, offset + i) for i, it in enumerate(data, start=1))
        return ListSnapshot(list_kind="top", as_of=as_of, entries=entries)

    def rising(
        self,
        *,
        period: Period,
        direction: Direction,
        min_players: int,
        limit: int,
        run_id: int | None = None,
    ) -> ListSnapshot:
        params = {
            "period": period,
            "direction": direction,
            "min_players": min_players,
            "limit": limit,
        }
        data, as_of = _envelope(self._get("/rising", params, "lists", run_id), list)
        entries = tuple(
            _summary_entry(it, i, _EXTRA_MOVER_FIELDS) for i, it in enumerate(data, start=1)
        )
        return ListSnapshot(list_kind=f"rising:{period}:{direction}", as_of=as_of, entries=entries)

    def search(self, *, query: str, limit: int, run_id: int | None = None) -> ListSnapshot:
        data, as_of = _envelope(
            self._get("/search", {"q": query, "limit": limit}, "search", run_id), list
        )
        entries = tuple(_summary_entry(it, i) for i, it in enumerate(data, start=1))
        # Lower-case the label so "Dino" and "dino" are stored as the same list.
        kind = f"search:{query.strip().lower()}"
        return ListSnapshot(list_kind=kind, as_of=as_of, entries=entries)

    # -- per game --------------------------------------------------------------------------

    def game(self, ref: GameRef, *, run_id: int | None = None) -> GameDetails:
        data, as_of = _envelope(self._get(f"/games/{ref.lookup_id}", {}, "stats", run_id), dict)
        found = _ref(data)
        if found is None:
            raise BadResponseError("game without place_id/universe_id")
        creator = data.get("creator") if isinstance(data.get("creator"), dict) else {}
        peak = data.get("all_time_peak") if isinstance(data.get("all_time_peak"), dict) else {}
        assert isinstance(creator, dict)
        assert isinstance(peak, dict)
        return GameDetails(
            ref=found,
            as_of=as_of,
            name=_opt_str(data.get("name")),
            category=_opt_str(data.get("category")),
            creator_name=_opt_str(creator.get("name")),
            creator_type=_opt_str(creator.get("type")),
            players_now=_opt_int(data.get("players_now")),
            visits=_opt_int(data.get("visits")),
            favourites=_opt_int(data.get("favourites")),
            likes=_opt_int(data.get("likes")),
            dislikes=_opt_int(data.get("dislikes")),
            likes_percent=_opt_float(data.get("likes_percent")),
            all_time_peak=_opt_int(peak.get("players")),
            all_time_peak_on=parse_iso(peak.get("on")) if isinstance(peak.get("on"), str) else None,
            created_on_roblox=parse_iso(data.get("created_on_roblox")),
            updated_on_roblox=parse_iso(data.get("updated_on_roblox")),
            tracked_since=parse_iso(data.get("tracked_since")),
        )

    def history(
        self, ref: GameRef, *, days: int, resolution: Resolution, run_id: int | None = None
    ) -> Series:
        data, as_of = _envelope(
            self._get(
                f"/games/{ref.lookup_id}/history",
                {"days": days, "resolution": resolution},
                "history",
                run_id,
            ),
            dict,
        )
        raw_points = data.get("points")
        if not isinstance(raw_points, list):
            raise BadResponseError("history without a points list")
        points: list[SeriesPoint] = []
        for p in raw_points:
            if not isinstance(p, dict):
                raise BadResponseError("history point is not an object")
            t = parse_iso(p.get("t"))
            if t is None:
                continue  # a point without a time is unusable; skip, don't invent one
            points.append(
                SeriesPoint(
                    t, _opt_float(p.get("players")), _opt_int(p.get("peak")), _opt_int(p.get("low"))
                )
            )
        returned = _opt_str(data.get("resolution"))
        res: Resolution = returned if returned in ("10min", "hour", "day") else resolution  # type: ignore[assignment]
        return Series(
            ref=_ref(data) or ref,
            resolution=res,
            as_of=as_of,
            range_from=parse_iso(data.get("from")),
            range_to=parse_iso(data.get("to")),
            points=tuple(points),
            vendor_gaps=_opt_int(data.get("gaps")),
        )

    def compare(self, refs: list[GameRef], *, days: int, run_id: int | None = None) -> list[Series]:
        if not 2 <= len(refs) <= 8:
            raise ValueError("compare takes 2 to 8 games")
        ids = ",".join(str(r.lookup_id) for r in refs)
        data, as_of = _envelope(
            self._get("/compare", {"ids": ids, "days": days}, "history", run_id), dict
        )
        games = data.get("games")
        if not isinstance(games, list):
            raise BadResponseError("compare without a games list")
        range_from, range_to = parse_iso(data.get("from")), parse_iso(data.get("to"))
        out: list[Series] = []
        for g in games:
            if not isinstance(g, dict) or not isinstance(g.get("daily"), list):
                raise BadResponseError("compare game without daily points")
            ref = _ref(g)
            if ref is None:
                continue
            pts = []
            for d in g["daily"]:
                if not isinstance(d, dict):
                    raise BadResponseError("daily point is not an object")
                t = parse_iso(d.get("date"))
                if t is not None:
                    pts.append(
                        SeriesPoint(t, _opt_float(d.get("players")), _opt_int(d.get("peak")))
                    )
            out.append(
                Series(
                    ref=ref,
                    resolution="day",
                    as_of=parse_iso(g.get("as_of")) or as_of,
                    range_from=range_from,
                    range_to=range_to,
                    points=tuple(pts),
                )
            )
        return out

    def changes(self, ref: GameRef, *, run_id: int | None = None) -> list[ChangeEvent]:
        data, _ = _envelope(
            self._get(f"/games/{ref.lookup_id}/changes", {}, "changes", run_id), dict
        )
        items = data.get("changes")
        if not isinstance(items, list):
            raise BadResponseError("changes without a list")
        out: list[ChangeEvent] = []
        for c in items:
            if not isinstance(c, dict):
                continue
            at = _changed_at(c.get("at"))
            kind = _opt_str(c.get("kind"))
            if at is not None and kind is not None:
                detail = _opt_str(c.get("id"))
                out.append(ChangeEvent(ref=ref, kind=kind, observed_at=at, detail=detail))
        return out
