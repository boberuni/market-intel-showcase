"""An in-process fake vendor that speaks CCUCheck's documented API, backed by the synthetic world.

How it works
------------
:class:`FakeVendor` is an ``httpx`` request handler. Plugged in as ``httpx.MockTransport``, it
answers ``/top``, ``/rising``, ``/charts``, ``/search``, ``/games/{id}``, ``/games/{id}/history``,
``/compare`` and ``/games/{id}/changes`` with JSON shaped like the real API (``{data, link,
as_of}``, string ids, ``RateLimit-*`` headers). It also mimics the provider's rules:

* a daily quota (429, ``window: day``) and a per-minute burst limit (429 with ``Retry-After``);
* history beyond the free window: 403 ``forbidden`` with ``max_days``;
* games found less than 14 days ago are hidden (404 ``not_available``, ``hidden: recent`` in charts).

For tests, :meth:`FakeVendor.inject` queues faults (500/503/429/401, timeouts, malformed JSON) on
matching paths. The client's retry and error handling can then be proven without a real server.
"""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

import httpx

from marketintel.demo.world import SynthGame, World
from marketintel.timeutil import DAY, HOUR, Clock, to_iso, utc_day

CHARTS = (
    ("top-playing-now", "Top Playing Now"),
    ("top-trending", "Top Trending"),
    ("up-and-coming", "Up-and-Coming"),
)


@dataclass
class Fault:
    path_prefix: str
    kind: str  # "500", "503", "429", "429-day", "401", "timeout", "malformed"
    remaining: int = 1


class FakeVendor:
    def __init__(
        self,
        world: World,
        clock: Clock,
        *,
        daily_limit: int = 1000,
        per_minute: int = 60,
        history_days: int = 30,
    ) -> None:
        self.world = world
        self.clock = clock
        self.daily_limit = daily_limit
        self.per_minute = per_minute
        self.history_days = history_days
        self.calls: dict[str, int] = {}
        self._minute: deque[int] = deque()
        self._faults: list[Fault] = []
        self.requests: list[str] = []  # paths served, for assertions

    # ---------------------------------------------------------------- test helpers

    def inject(self, path_prefix: str, kind: str, times: int = 1) -> None:
        self._faults.append(Fault(path_prefix, kind, times))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # ---------------------------------------------------------------- plumbing

    def _headers(self, used: int) -> dict[str, str]:
        now = self.clock.now()
        reset = DAY - (now % DAY)
        return {
            "RateLimit-Limit": str(self.daily_limit),
            "RateLimit-Remaining": str(max(0, self.daily_limit - used)),
            "RateLimit-Reset": str(reset),
            "RateLimit-Policy": f"{self.daily_limit};w=86400",
            "Content-Type": "application/json",
        }

    def _error(self, status: int, code: str, used: int, **extra: Any) -> httpx.Response:
        body = {
            "error": {
                "code": code,
                "message": code.replace("_", " "),
                "status": status,
                "docs": "https://synthetic.invalid/docs",
                **extra,
            }
        }
        headers = self._headers(used)
        if "retry_after" in extra:
            headers["Retry-After"] = str(extra["retry_after"])
        return httpx.Response(status, headers=headers, content=json.dumps(body).encode())

    def _ok(self, data: Any, used: int) -> httpx.Response:
        body = {
            "data": data,
            "link": "https://synthetic.invalid/",
            "as_of": to_iso(self.clock.now()),
        }
        return httpx.Response(200, headers=self._headers(used), content=json.dumps(body).encode())

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        self.requests.append(path)
        now = self.clock.now()
        day = utc_day(now)
        used = self.calls.get(day, 0) + 1
        self.calls[day] = used

        for f in self._faults:
            if f.remaining > 0 and path.startswith(f.path_prefix):
                f.remaining -= 1
                if f.kind == "timeout":
                    raise httpx.ReadTimeout("synthetic timeout", request=request)
                if f.kind == "malformed":
                    return httpx.Response(200, headers=self._headers(used), content=b"{not json")
                if f.kind == "429":
                    return self._error(
                        429,
                        "rate_limited",
                        used,
                        window="minute",
                        scope="burst",
                        retry_after=7,
                        reset_at=to_iso(now + 7),
                    )
                if f.kind == "429-day":
                    return self._error(
                        429,
                        "rate_limited",
                        used,
                        window="day",
                        scope="plan",
                        retry_after=DAY - now % DAY,
                        reset_at=to_iso(now),
                    )
                if f.kind == "401":
                    return self._error(401, "invalid_key", used)
                return self._error(int(f.kind), "unavailable", used)

        if used > self.daily_limit:
            return self._error(
                429,
                "rate_limited",
                used,
                window="day",
                scope="plan",
                retry_after=DAY - now % DAY,
                reset_at=to_iso(now),
            )
        while self._minute and self._minute[0] <= now - 60:
            self._minute.popleft()
        if len(self._minute) >= self.per_minute:
            wait = max(1, 60 - (now - self._minute[0]))
            return self._error(
                429,
                "rate_limited",
                used,
                window="minute",
                scope="burst",
                retry_after=wait,
                reset_at=to_iso(now + wait),
            )
        self._minute.append(now)

        q = {k: v[-1] for k, v in parse_qs(request.url.query.decode()).items()}
        try:
            return self._route(path, q, now, used)
        except _NotAvailable:
            return self._error(404, "not_available", used)
        except _NotFound:
            return self._error(404, "not_found", used)
        except _Forbidden as exc:
            return self._error(403, "forbidden", used, max_days=exc.max_days)
        except (KeyError, ValueError):
            return self._error(400, "bad_request", used)

    # ---------------------------------------------------------------- endpoints

    def _route(self, path: str, q: dict[str, str], now: int, used: int) -> httpx.Response:
        parts = [p for p in path.split("/") if p]
        if parts == ["top"]:
            return self._ok(
                self._top(now, int(q.get("offset", 0)), int(q.get("limit", 25)), q.get("tag")), used
            )
        if parts == ["rising"]:
            return self._ok(
                self._rising(
                    now,
                    q.get("period", "week"),
                    q.get("direction", "rising"),
                    int(q.get("min_players", 500)),
                    int(q.get("limit", 25)),
                ),
                used,
            )
        if parts == ["charts"]:
            return self._ok(self._charts(now, int(q.get("limit", 10))), used)
        if parts == ["search"]:
            return self._ok(self._search(now, q["q"], int(q.get("limit", 10))), used)
        if parts == ["compare"]:
            return self._ok(self._compare(now, q["ids"], int(q.get("days", 30))), used)
        if len(parts) >= 2 and parts[0] == "games":
            g = self._game_or_404(int(parts[1]), now)
            if len(parts) == 2:
                return self._ok(self._game(g, now), used)
            if parts[2] == "history":
                return self._ok(
                    self._history(g, now, int(q.get("days", 7)), q.get("resolution", "auto")), used
                )
            if parts[2] == "changes":
                return self._ok(self._changes(g, now), used)
        raise _NotFound

    def _visible(self, now: int) -> list[SynthGame]:
        return [g for g in self.world.games if not self.world.hidden(g, now)]

    def _game_or_404(self, any_id: int, now: int) -> SynthGame:
        g = self.world.by_place.get(any_id) or self.world.by_universe.get(any_id)
        if g is None:
            raise _NotFound
        if self.world.hidden(g, now):
            raise _NotAvailable
        return g

    def _now_players(self, g: SynthGame, now: int) -> int | None:
        return self.world.players(g, now - HOUR)

    def _avg(self, g: SynthGame, start: int, end: int) -> float:
        # Vendors compute movers from their smoothed series; use the daily truth level here.
        days = max(1, (end - start) // DAY)
        return sum(self.world.level(g, start + i * DAY + 12 * HOUR) for i in range(days)) / days

    def _summary(self, g: SynthGame, now: int) -> dict[str, Any]:
        visits = self.world.visits(g, now)
        return {
            "place_id": str(g.place_id),
            "name": g.name,
            "players_now": self._now_players(g, now),
            "visits": visits,
            "likes_percent": round(g.like_ratio * 100, 1),
            "favourites": None if visits is None else round(visits * g.fav_rate),
            "category": g.category,
            "as_of": to_iso(now),
            "link": f"https://synthetic.invalid/game/{g.place_id}",
        }

    def _top(self, now: int, offset: int, limit: int, tag: str | None) -> list[dict[str, Any]]:
        games = [g for g in self._visible(now) if tag is None or g.category == tag]
        games.sort(key=lambda g: -(self._now_players(g, now) or 0))
        page = games[offset : offset + min(limit, 100)]
        return [{"rank": offset + i + 1, **self._summary(g, now)} for i, g in enumerate(page)]

    def _rising(
        self, now: int, period: str, direction: str, min_players: int, limit: int
    ) -> list[dict[str, Any]]:
        span = DAY if period == "day" else 7 * DAY
        rows = []
        for g in self._visible(now):
            recent = self._avg(g, now - span, now)
            previous = self._avg(g, now - 2 * span, now - span)
            if max(recent, previous) < min_players or previous <= 0:
                continue
            change = (recent - previous) / previous * 100
            if (direction == "rising") == (change > 0):
                rows.append((change, g, recent, previous))
        rows.sort(key=lambda r: -abs(r[0]))
        return [
            {
                "rank": i + 1,
                **self._summary(g, now),
                "previous_average": round(prev),
                "recent_average": round(rec),
                "change_percent": round(ch, 1),
            }
            for i, (ch, g, rec, prev) in enumerate(rows[: min(limit, 100)])
        ]

    def _charts(self, now: int, limit: int) -> list[dict[str, Any]]:
        everyone = [g for g in self.world.games if g.created_at <= now]
        scored: dict[str, list[tuple[float, SynthGame]]] = {k: [] for k, _ in CHARTS}
        for g in everyone:
            cur = self.world.level(g, now)
            prev = self.world.level(g, now - DAY)
            scored["top-playing-now"].append((cur, g))
            if cur >= 50:
                scored["top-trending"].append((math.log((cur + 50) / (prev + 50)), g))
            if now - g.created_at < 120 * DAY and cur >= 20:
                scored["up-and-coming"].append((math.log((cur + 20) / (prev + 20)) + cur / 1e5, g))
        out = []
        for key, name in CHARTS:
            ranked = sorted(scored[key], key=lambda x: -x[0])[: min(limit, 100)]
            entries = []
            for i, (_, g) in enumerate(ranked, start=1):
                hidden = self.world.hidden(g, now)
                entries.append(
                    {
                        "rank": i,
                        "players": self._now_players(g, now),
                        "yesterday": self.world.players(g, now - DAY),
                        "week_ago": self.world.players(g, now - 7 * DAY),
                        "best": i,
                        "days_in_chart": 1 + int((now - g.created_at) // DAY) % 9,
                        "status": "new" if now - g.created_at < 10 * DAY else None,
                        "game": None
                        if hidden
                        else {
                            "place_id": str(g.place_id),
                            "name": g.name,
                            "link": "https://synthetic.invalid/",
                        },
                        "hidden": "recent" if hidden else None,
                    }
                )
            out.append({"key": key, "name": name, "total": len(entries), "entries": entries})
        return out

    def _search(self, now: int, query: str, limit: int) -> list[dict[str, Any]]:
        if not 2 <= len(query) <= 80:
            raise ValueError("bad query")
        ql = query.lower()
        hits = [g for g in self._visible(now) if ql in g.name.lower() or ql in g.category.lower()]
        hits.sort(key=lambda g: -(self._now_players(g, now) or 0))
        return [self._summary(g, now) for g in hits[: min(limit, 50)]]

    def _game(self, g: SynthGame, now: int) -> dict[str, Any]:
        visits = self.world.visits(g, now)
        likes = None if visits is None else round(visits * 0.01 * g.like_ratio)
        dislikes = None if visits is None else round(visits * 0.01 * (1 - g.like_ratio))
        peak = self.world.all_time_peak(g, now)
        peak_day = self.world.all_time_peak_day(g, now)
        return {
            **self._summary(g, now),
            "universe_id": str(g.universe_id),
            "creator": {"name": g.creator_name, "type": g.creator_type},
            "likes": likes,
            "dislikes": dislikes,
            "all_time_peak": None
            if peak is None or peak_day is None
            else {"players": peak, "on": to_iso(peak_day)[:10]},
            "tracked_since": to_iso(g.vendor_found_at)[:10],
            "history_from": to_iso(max(g.vendor_found_at, self.world.vendor_start))[:10],
            "created_on_roblox": to_iso(g.created_at),
            "updated_on_roblox": to_iso(self.world.last_update(g, now)),
        }

    def _history(self, g: SynthGame, now: int, days: int, resolution: str) -> dict[str, Any]:
        if days > self.history_days:
            raise _Forbidden(self.history_days)
        if days < 1:
            raise ValueError("days")
        if resolution == "auto":
            resolution = "10min" if days <= 1 else ("hour" if days <= 90 else "day")
        end = now - (now % HOUR)
        start = end - days * DAY
        points: list[dict[str, Any]] = []
        gaps = 0
        if resolution == "day":
            for d in range(start - start % DAY, end, DAY):
                avg, peak = self.world.daily(g, d)
                if avg is None:
                    gaps += 1
                    continue
                points.append({"t": to_iso(d), "players": avg, "peak": peak, "low": None})
        else:
            step = HOUR if resolution == "hour" else 600
            for t in range(start, end, step):
                avg, peak, low = self.world.bucket(g, t)
                if avg is None:
                    gaps += 1
                    continue
                points.append({"t": to_iso(t), "players": avg, "peak": peak, "low": low})
        return {
            "place_id": str(g.place_id),
            "name": g.name,
            "resolution": resolution,
            "from": to_iso(start),
            "to": to_iso(end),
            "gaps": gaps,
            "points": points,
            "summary": {"points": len(points)},
        }

    def _compare(self, now: int, ids: str, days: int) -> dict[str, Any]:
        id_list = [int(x) for x in ids.split(",") if x]
        if not 2 <= len(id_list) <= 8:
            raise ValueError("ids")
        if days > self.history_days:
            raise _Forbidden(self.history_days)
        end = now - (now % DAY)
        start = end - days * DAY
        games = []
        for any_id in id_list:
            g = self._game_or_404(any_id, now)
            daily = []
            for d in range(start, end, DAY):
                avg, peak = self.world.daily(g, d)
                if avg is not None:
                    daily.append({"date": to_iso(d)[:10], "players": avg, "peak": peak})
            games.append(
                {
                    "place_id": str(g.place_id),
                    "name": g.name,
                    "players_now": self._now_players(g, now),
                    "as_of": to_iso(now),
                    "summary": {"points": len(daily)},
                    "daily": daily,
                    "link": "https://synthetic.invalid/",
                }
            )
        return {"days": days, "from": to_iso(start), "to": to_iso(end), "games": games}

    def _changes(self, g: SynthGame, now: int) -> dict[str, Any]:
        at = self.world.last_update(g, now)
        return {
            "place_id": str(g.place_id),
            "name": g.name,
            "since": None,
            "total": 1,
            "locked": True,
            "changes": [{"id": f"upd-{at}", "kind": "update", "at": at}],
        }


class _NotFound(Exception):
    pass


class _NotAvailable(Exception):
    pass


class _Forbidden(Exception):
    def __init__(self, max_days: int) -> None:
        super().__init__("forbidden")
        self.max_days = max_days
