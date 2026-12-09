"""A deterministic synthetic Roblox-like market, with ground truth.

How it works
------------
Each fictional game (e.g. "Lava Llama Tycoon") gets a *pattern* and parameters drawn from a
seeded random generator: flat, breakout, sustained growth, spike, update bump, decline,
resurgence, tiny-but-rising or new launch. Its player count at any hour is::

    players = level(t) x time_of_day(t) x weekend(t) x noise(game, hour)

* ``level(t)`` is the smooth trend of the pattern (the *ground truth* a trend detector should
  recover). Nothing exists before the game's creation date.
* ``time_of_day``: an evening peak around 20:00 UTC. ``weekend``: +15 % on Saturday and Sunday.
* ``noise``: about 8 % log-normal, from a hash of (seed, game, hour). The same inputs always give
  the same number, so no state is kept and any hour can be computed on demand.
* **Missing data**: about 2 % of hours and a few whole days per game have no reading (``None``),
  as with a real tracker. These are never zeros; a real 0 means nobody was playing.

Visits come from Little's law: arrivals per hour = players x 60 / average session minutes, summed
since creation. Favourites and likes are fixed fractions of visits.

Everything here is fictional. Place ids start at 9,100,000,000 so they can't be mistaken for real
games, and names come from word lists.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property

from marketintel.timeutil import DAY, HOUR

_MASK = (1 << 64) - 1

PATTERNS = (
    "flat",
    "breakout",
    "sustained",
    "spike",
    "update_bump",
    "decline",
    "resurgence",
    "tiny_rising",
    "new_launch",
)
# Rough mix: most games are flat or slowly declining, as in a real market.
_PATTERN_WEIGHTS = (0.34, 0.07, 0.09, 0.07, 0.08, 0.14, 0.06, 0.08, 0.07)

_ADJ = (
    "Lava",
    "Frosty",
    "Turbo",
    "Cosmic",
    "Tiny",
    "Mega",
    "Sneaky",
    "Golden",
    "Neon",
    "Jolly",
    "Rusty",
    "Crystal",
    "Thunder",
    "Sleepy",
    "Pixel",
    "Wild",
    "Shadow",
    "Bubbly",
    "Rocket",
    "Mossy",
)
_NOUN = (
    "Llama",
    "Dino",
    "Otter",
    "Robot",
    "Pirate",
    "Wizard",
    "Ninja",
    "Penguin",
    "Dragon",
    "Slime",
    "Taco",
    "Cactus",
    "Ghost",
    "Hamster",
    "Knight",
    "Panda",
    "Comet",
    "Mushroom",
    "Yeti",
    "Gecko",
)
_GENRE = (
    ("Tycoon", "Tycoon"),
    ("Simulator", "Simulation"),
    ("Obby", "Obby & Platformer"),
    ("Tower Defense", "Strategy"),
    ("Survival", "Survival"),
    ("Hangout", "Social"),
    ("Racing", "Sports & Racing"),
    ("Horror", "Horror"),
    ("RNG", "RPG"),
    ("Farm", "Simulation"),
    ("Catchers", "Simulation"),
    ("Battle", "Action"),
)


def _splitmix(x: int) -> int:
    x = (x + 0x9E3779B97F4A7C15) & _MASK
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & _MASK
    return x ^ (x >> 31)


def u01(*parts: int) -> float:
    """Deterministic uniform number in [0, 1) from integers (a stateless hash)."""
    h = 0x1234567
    for p in parts:
        h = _splitmix(h ^ (p & _MASK))
    return (h >> 11) / float(1 << 53)


def _normal(*parts: int) -> float:
    a = max(u01(*parts, 1), 1e-12)
    b = u01(*parts, 2)
    return math.sqrt(-2.0 * math.log(a)) * math.cos(2.0 * math.pi * b)


def _sigmoid(x: float) -> float:
    if x < -40:
        return 0.0
    if x > 40:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


@dataclass(frozen=True)
class SynthGame:
    index: int
    place_id: int
    universe_id: int
    name: str
    category: str
    creator_name: str
    creator_type: str
    created_at: int
    vendor_found_at: int
    base: float
    pattern: str
    params: dict[str, float] = field(hash=False)
    session_min: float = 20.0
    fav_rate: float = 0.002
    like_ratio: float = 0.85
    update_every_days: float = 7.0


class World:
    """The synthetic market. ``anchor`` is "day 0" (patterns are placed relative to it)."""

    def __init__(
        self,
        *,
        seed: int,
        n_games: int,
        anchor: int,
        vendor_start: int | None = None,
        gap_rate: float = 0.02,
    ) -> None:
        self.seed = seed
        self.anchor = anchor - (anchor % DAY)
        self.vendor_start = vendor_start if vendor_start is not None else self.anchor - 300 * DAY
        self.gap_rate = gap_rate
        self.games = [self._make_game(i) for i in range(n_games)]
        self.by_place = {g.place_id: g for g in self.games}
        self.by_universe = {g.universe_id: g for g in self.games}
        self._cum_cache: dict[int, tuple[int, list[float], list[float], list[int]]] = {}

    # ---------------------------------------------------------------- generation

    def _r(self, i: int, k: int) -> float:
        return u01(self.seed, i, k)

    def _make_game(self, i: int) -> SynthGame:
        def r(k: int) -> float:
            return self._r(i, k)

        roll, acc, pattern = r(1), 0.0, PATTERNS[0]
        for name, w in zip(PATTERNS, _PATTERN_WEIGHTS, strict=True):
            acc += w
            if roll < acc:
                pattern = name
                break
        genre, category = _GENRE[int(r(2) * len(_GENRE))]
        name = f"{_ADJ[int(r(3) * len(_ADJ))]} {_NOUN[int(r(4) * len(_NOUN))]} {genre}"
        if r(5) < 0.3:
            name += f" {int(r(6) * 9) + 2}"
        base = math.exp(math.log(40) + r(7) * (math.log(25_000) - math.log(40)))  # 40..25k
        created = self.anchor - int((60 + r(8) * 1400) * DAY)
        params: dict[str, float] = {}
        if pattern == "breakout":
            params = {"t0": -6 + r(9) * 20, "mult": 3 + r(10) * 12, "width": 0.8 + r(11) * 2}
            base = min(base, 2_000.0)
        elif pattern == "sustained":
            params = {"t0": -20 + r(9) * 10, "rate": 0.03 + r(10) * 0.07, "dur": 25 + r(11) * 30}
        elif pattern == "spike":
            params = {"t0": -5 + r(9) * 18, "mult": 3 + r(10) * 5, "width": 0.5 + r(11) * 0.8}
        elif pattern == "update_bump":
            params = {"t0": -5 + r(9) * 18, "mult": 1.6 + r(10) * 1.6, "decay": 2 + r(11) * 3}
        elif pattern == "decline":
            params = {"t0": -30 + r(9) * 20, "rate": 0.02 + r(10) * 0.05, "dur": 30 + r(11) * 40}
        elif pattern == "resurgence":
            params = {
                "old_peak_day": -500 + r(9) * 250,
                "old_mult": 8 + r(10) * 20,
                "t0": -4 + r(11) * 14,
                "rate": 0.05 + r(12) * 0.08,
                "dur": 20,
            }
            base = min(base, 600.0)
            created = self.anchor - int((800 + r(13) * 900) * DAY)
        elif pattern == "tiny_rising":
            base = 8 + r(9) * 50
            params = {"t0": -15 + r(10) * 10, "rate": 0.04 + r(11) * 0.06, "dur": 40}
        elif pattern == "new_launch":
            created = self.anchor - int((2 + r(9) * 28) * DAY)
            params = {"ramp": 1.5 + r(10) * 4}
        found = max(created + DAY + int(r(14) * 3 * DAY), self.vendor_start)
        creator_type = "Group" if r(15) < 0.6 else "User"
        creator = f"{_NOUN[int(r(16) * len(_NOUN))]}{_ADJ[int(r(17) * len(_ADJ))]}Studio"
        return SynthGame(
            index=i,
            place_id=9_100_000_000 + i,
            universe_id=8_100_000_000 + i,
            name=name,
            category=category,
            creator_name=creator,
            creator_type=creator_type,
            created_at=created,
            vendor_found_at=found,
            base=round(base, 2),
            pattern=pattern,
            params=params,
            session_min=8 + r(18) * 40,
            fav_rate=0.0005 + r(19) * 0.004,
            like_ratio=0.6 + r(20) * 0.35,
            update_every_days=3 + r(21) * 25,
        )

    # ---------------------------------------------------------------- the truth

    def level(self, g: SynthGame, t: int) -> float:
        """The smooth expected player count (ground truth), 0 before creation."""
        if t < g.created_at:
            return 0.0
        d = (t - self.anchor) / DAY
        p, b = g.params, g.base
        if g.pattern == "breakout":
            v = b * (1 + (p["mult"] - 1) * _sigmoid((d - p["t0"]) / p["width"]))
        elif g.pattern in ("sustained", "tiny_rising"):
            v = b * math.exp(p["rate"] * min(max(d - p["t0"], 0.0), p["dur"]))
        elif g.pattern == "decline":
            v = b * math.exp(-p["rate"] * min(max(d - p["t0"], 0.0), p["dur"]))
        elif g.pattern == "spike":
            v = b * (1 + (p["mult"] - 1) * math.exp(-(((d - p["t0"]) / p["width"]) ** 2)))
        elif g.pattern == "update_bump":
            v = (
                b * (1 + (p["mult"] - 1) * math.exp(-(d - p["t0"]) / p["decay"]))
                if d >= p["t0"]
                else b
            )
        elif g.pattern == "resurgence":
            old = 1 + (p["old_mult"] - 1) * math.exp(-(((d - p["old_peak_day"]) / 70) ** 2))
            v = b * old * math.exp(p["rate"] * min(max(d - p["t0"], 0.0), p["dur"]))
        elif g.pattern == "new_launch":
            age_days = (t - g.created_at) / DAY
            v = b * _sigmoid((age_days - p["ramp"]) / 1.2)
        else:
            v = b
        ramp = min(1.0, (t - g.created_at) / (2 * DAY))  # launches ramp up over ~2 days
        return v * ramp

    # ---------------------------------------------------------------- observations

    @staticmethod
    def _cycle(t: int) -> float:
        hour = (t % DAY) / HOUR
        weekday = ((t // DAY) + 3) % 7  # 1970-01-01 was a Thursday; 5 = Sat, 6 = Sun
        weekend = 1.15 if weekday >= 5 else 1.0
        return (1 + 0.35 * math.cos(2 * math.pi * (hour - 20) / 24)) * weekend

    def is_missing(self, g: SynthGame, hour_start: int) -> bool:
        h = hour_start // HOUR
        day = hour_start // DAY
        return (
            u01(self.seed, g.index, day, 77) < 0.008
            or u01(self.seed, g.index, h, 99) < self.gap_rate
        )

    def players(self, g: SynthGame, hour_start: int) -> int | None:
        """Hourly average players, or None if the tracker has no reading for that hour."""
        hour_start -= hour_start % HOUR
        if hour_start < g.created_at or self.is_missing(g, hour_start):
            return None
        noise = math.exp(0.08 * _normal(self.seed, g.index, hour_start // HOUR))
        return max(0, round(self.level(g, hour_start) * self._cycle(hour_start) * noise))

    def bucket(self, g: SynthGame, hour_start: int) -> tuple[int | None, int | None, int | None]:
        """(average, peak, low) for an hour bucket."""
        avg = self.players(g, hour_start)
        if avg is None:
            return None, None, None
        spread = 0.05 + 0.1 * u01(self.seed, g.index, hour_start // HOUR, 5)
        return avg, round(avg * (1 + spread)), round(avg * (1 - spread))

    def daily(self, g: SynthGame, day_start: int) -> tuple[int | None, int | None]:
        """(daily average, daily peak) from the hourly readings that exist."""
        vals = [self.bucket(g, day_start + h * HOUR) for h in range(24)]
        avgs = [v[0] for v in vals if v[0] is not None]
        peaks = [v[1] for v in vals if v[1] is not None]
        if len(avgs) < 6:  # too little data that day: report nothing rather than a guess
            return None, None
        return round(sum(avgs) / len(avgs)), max(peaks)

    def _cumulative(self, g: SynthGame) -> tuple[int, list[float], list[float], list[int]]:
        """Per day since creation: cumulative visits, the running all-time peak, and the day
        that peak was set (cached per game)."""
        cached = self._cum_cache.get(g.index)
        if cached is not None:
            return cached
        start = g.created_at - (g.created_at % DAY)
        end = self.anchor + 120 * DAY
        visits: list[float] = []
        peaks: list[float] = []
        peak_days: list[int] = []
        total, best, best_day = 0.0, 0.0, start
        for day in range(start, end, DAY):
            mean_level = self.level(g, day + 12 * HOUR)
            total += mean_level * 24 * 60 / g.session_min
            visits.append(total)
            if day >= self.vendor_start and mean_level * 1.4 > best:
                best, best_day = mean_level * 1.4, day
            peaks.append(best)
            peak_days.append(best_day)
        result = (start, visits, peaks, peak_days)
        self._cum_cache[g.index] = result
        return result

    def visits(self, g: SynthGame, t: int) -> int | None:
        if t < g.created_at:
            return None
        start, cum, _, _ = self._cumulative(g)
        i = min(max((t - start) // DAY, 0), len(cum) - 1)
        return round(cum[i])

    def all_time_peak(self, g: SynthGame, t: int) -> int | None:
        start, _, peaks, _ = self._cumulative(g)
        i = min(max((t - start) // DAY, 0), len(peaks) - 1)
        return round(peaks[i]) if peaks[i] > 0 else None

    def all_time_peak_day(self, g: SynthGame, t: int) -> int | None:
        """The day the all-time peak (as of ``t``) was set."""
        start, _, peaks, peak_days = self._cumulative(g)
        i = min(max((t - start) // DAY, 0), len(peaks) - 1)
        return peak_days[i] if peaks[i] > 0 else None

    def last_update(self, g: SynthGame, t: int) -> int:
        """Games publish updates on a regular-ish cadence; update_bump games update at t0."""
        if g.pattern == "update_bump":
            t0 = self.anchor + int(g.params["t0"] * DAY)
            if t >= t0:
                return t0
        period = int(g.update_every_days * DAY)
        k = (t - g.created_at) // period
        return g.created_at + k * period

    def hidden(self, g: SynthGame, t: int) -> bool:
        """Mimics CCUCheck: games it found less than 14 days ago are hidden."""
        return t < g.created_at or t - g.vendor_found_at < 14 * DAY

    @cached_property
    def truth_rows(self) -> list[tuple[int, str, str, dict[str, float]]]:
        return [
            (
                g.place_id,
                g.name,
                g.pattern,
                dict(g.params, base=g.base, created_at=float(g.created_at)),
            )
            for g in self.games
        ]
