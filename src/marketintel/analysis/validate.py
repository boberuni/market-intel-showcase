"""Checking the method against known answers (synthetic data only).

How it works
------------
The demo world plants a pattern in every fictional game and can report each game's true,
noise-free level at any moment (``demo/world.py``). That gives three checks
(``docs/methodology.md`` section 11.3):

1. **Detection.** The same rules are run twice: on the data the collector actually stored
   (noisy, with daily and weekly rhythm, gaps and a day of lag) and on the planted level with
   none of that. A category list should be nearly the same both times. *Precision* is the share
   of listed games that the clean run also lists; *recall* is the share of the clean run's games
   that were found.
2. **Prediction.** Rank games by the momentum score and ask how many of the top 20 really had
   a level at least 1.5 times higher 14 days later. The same question is asked of three simple
   rankings: current size, plain 7-day change, and random order. A score that cannot beat
   those is not worth having.
3. **What landed where.** A table of category against planted pattern.

Every evaluation date uses only rows that had been ingested by that date (``as_known=True``).

**What passing means:** the code implements the method, and the method survives noise and gaps
of the kind the generator makes. It does *not* show the method works on real games: the planted
shapes are smooth, and the same author wrote the generator and the detector.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field, replace

from marketintel.analysis.categories import CATEGORIES, TITLES, CategoryResult
from marketintel.analysis.engine import bootstrap_end, choose_anchor, load_inputs, score_inputs
from marketintel.analysis.features import Features, GameInputs
from marketintel.analysis.market import compute_index, load_top_snapshots
from marketintel.analysis.params import MethodParams
from marketintel.analysis.stats import precision_at_k, spearman
from marketintel.demo.world import SynthGame, World
from marketintel.timeutil import DAY, HOUR, to_iso
from marketintel.wiring import world_from_meta

OUTCOME_DAYS = 14
OUTCOME_RATIO = 1.5
TOP_K = 20
RANKINGS = ("momentum", "G only", "slope only", "size", "plain 7d")


@dataclass(frozen=True)
class DateResult:
    at: int
    anchor: int
    pool: int  # games that every ranking could rank
    base_rate: float  # share of the pool that met the outcome (what random order scores)
    precision: dict[str, float | None]
    spearman: dict[str, float | None]


@dataclass
class Detection:
    listed: int = 0  # by the method, on stored data
    ideal: int = 0  # by the same rules on the planted level
    both: int = 0

    @property
    def precision(self) -> float | None:
        return self.both / self.listed if self.listed else None

    @property
    def recall(self) -> float | None:
        return self.both / self.ideal if self.ideal else None


@dataclass(frozen=True)
class ValidationReport:
    method_version: str
    dates: list[DateResult]
    detection: dict[str, Detection]
    confusion: dict[str, dict[str, int]]  # category -> planted pattern -> games (latest date)
    followed_patterns: dict[str, int] = field(default_factory=dict)


def _ideal_inputs(world: World, g: GameInputs, game: SynthGame, anchor: int) -> GameInputs:
    """The same game with the planted level in place of what was observed.

    Same time span and same resolution, but no noise, no daily or weekly rhythm and no gaps.
    """
    hours: dict[int, float] = {}
    if g.hours:
        for t in range(min(g.hours), max(g.hours) + HOUR, HOUR):
            level = world.level(game, t)
            if level > 0:
                hours[t] = level
    vendor_days: dict[int, float] = {}
    if g.vendor_days:
        for d in range(min(g.vendor_days), max(max(g.vendor_days) + DAY, anchor), DAY):
            level = world.level(game, d + 12 * HOUR)
            if level > 0 and d <= max(g.vendor_days):
                vendor_days[d] = level
    return replace(g, hours=hours, vendor_days=vendor_days)


def _prediction(
    world: World, games: dict[int, SynthGame], features: list[Features], at: int, anchor: int
) -> DateResult:
    rows: list[tuple[Features, float]] = []
    for f in features:
        game = games.get(f.game_id)
        size = f.recent_mean if f.recent_mean is not None else f.last_day_mean
        if game is None or f.momentum is None or f.naive_change_7d is None or size is None:
            continue
        level_now = world.level(game, anchor)
        level_later = world.level(game, anchor + OUTCOME_DAYS * DAY)
        if level_now <= 0:
            continue
        rows.append((f, level_later / level_now))
    realised = [math.log(max(ratio, 1e-9)) for _, ratio in rows]
    scores: dict[str, list[float]] = {
        "momentum": [f.momentum or 0.0 for f, _ in rows],
        "G only": [f.growth if f.growth is not None else -9.0 for f, _ in rows],
        "slope only": [f.slope14 if f.slope14 is not None else -9.0 for f, _ in rows],
        "size": [
            f.recent_mean if f.recent_mean is not None else (f.last_day_mean or 0.0)
            for f, _ in rows
        ],
        "plain 7d": [f.naive_change_7d or 0.0 for f, _ in rows],
    }
    precision: dict[str, float | None] = {}
    rank_corr: dict[str, float | None] = {}
    for name, values in scores.items():
        # Ties are broken by game id, so the result does not depend on row order.
        order = sorted(range(len(rows)), key=lambda i: (-values[i], rows[i][0].game_id))
        precision[name] = precision_at_k([rows[i][1] >= OUTCOME_RATIO for i in order], TOP_K)
        rank_corr[name] = spearman(values, realised)
    hits = sum(1 for _, ratio in rows if ratio >= OUTCOME_RATIO)
    return DateResult(
        at=at,
        anchor=anchor,
        pool=len(rows),
        base_rate=hits / len(rows) if rows else 0.0,
        precision=precision,
        spearman=rank_corr,
    )


def validate_demo(
    conn: sqlite3.Connection,
    params: MethodParams,
    *,
    now: int,
    evaluations: int = 4,
    step_days: int = 3,
) -> ValidationReport:
    """Run the three checks on a demo database, at ``evaluations`` dates ``step_days`` apart."""
    world = world_from_meta(conn)
    games = {
        int(game_id): world.by_place[int(place_id)]
        for game_id, place_id in conn.execute(
            "SELECT game_id, place_id FROM games WHERE place_id IS NOT NULL"
        )
        if int(place_id) in world.by_place
    }
    first_run = conn.execute(
        "SELECT MIN(started_at) FROM collection_runs WHERE source = 'synthetic'"
    ).fetchone()[0]
    earliest = (int(first_run) if first_run is not None else now) + 2 * DAY

    dates: list[DateResult] = []
    detection = {c: Detection() for c in CATEGORIES}
    confusion: dict[str, dict[str, int]] = {c: {} for c in CATEGORIES}
    followed: dict[str, int] = {}
    for i in range(evaluations):
        at = now - i * step_days * DAY
        if at < earliest:
            break
        inputs = load_inputs(conn, "synthetic", now=at, params=params, as_known=True)
        anchor = choose_anchor(inputs, at, params)
        index = compute_index(load_top_snapshots(conn, "synthetic", until=at, as_known_at=at))
        bootstrap_until = bootstrap_end(conn, "synthetic", at, params)

        def score(batch: list[GameInputs]) -> tuple[list[Features], dict[str, CategoryResult]]:
            features, lists, _ = score_inputs(
                batch,
                anchor=anchor,  # noqa: B023 (called before the loop moves on)
                now=at,  # noqa: B023
                params=params,
                index=index,  # noqa: B023
                bootstrap_until=bootstrap_until,  # noqa: B023
            )
            return features, lists

        features, observed = score(inputs)
        _, ideal = score([_ideal_inputs(world, g, games[g.game_id], anchor) for g in inputs])

        dates.append(_prediction(world, games, features, at, anchor))
        for category in CATEGORIES:
            found = {m.game_id for m in observed[category].members}
            wanted = {m.game_id for m in ideal[category].members}
            d = detection[category]
            d.listed += len(found)
            d.ideal += len(wanted)
            d.both += len(found & wanted)
            if i == 0:
                for game_id in found:
                    pattern = games[game_id].pattern
                    confusion[category][pattern] = confusion[category].get(pattern, 0) + 1
        if i == 0:
            for g in inputs:
                pattern = games[g.game_id].pattern
                followed[pattern] = followed.get(pattern, 0) + 1
    return ValidationReport(params.version, dates, detection, confusion, followed)


def _fmt(value: float | None, spec: str = ".2f") -> str:
    return "  n/a" if value is None else format(value, spec)


def _mean(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None


def format_validation(r: ValidationReport) -> str:
    lines = [
        f"Validation on SYNTHETIC data, method {r.method_version}",
        "This shows the code implements the method and that the method copes with the noise and",
        "gaps the generator makes. It is not evidence that the method works on real games.",
        "",
        "1. Detection: the same rules on stored data vs on the planted, noise-free level",
        f"   ({len(r.dates)} evaluation date(s) pooled)",
        f"   {'category':<24}{'listed':>7}{'ideal':>7}{'both':>6}{'precision':>11}{'recall':>8}",
    ]
    for category in CATEGORIES:
        d = r.detection[category]
        lines.append(
            f"   {TITLES[category]:<24}{d.listed:>7}{d.ideal:>7}{d.both:>6}"
            f"{_fmt(d.precision):>11}{_fmt(d.recall):>8}"
        )
    lines += [
        "",
        f"2. Prediction: was the planted level >= {OUTCOME_RATIO}x after {OUTCOME_DAYS} days?",
        f"   precision@{TOP_K} per evaluation date (random order scores the base rate)",
        f"   {'data as of':<12}{'games':>6}{'base rate':>11}"
        + "".join(f"{name:>11}" for name in RANKINGS),
    ]
    for date in r.dates:
        lines.append(
            f"   {to_iso(date.at)[:10]:<12}{date.pool:>6}{date.base_rate:>11.2f}"
            + "".join(f"{_fmt(date.precision[name]):>11}" for name in RANKINGS)
        )
    if r.dates:
        lines.append(
            f"   {'mean':<12}{'':>6}{_fmt(_mean([x.base_rate for x in r.dates])):>11}"
            + "".join(
                f"{_fmt(_mean([x.precision[name] for x in r.dates])):>11}" for name in RANKINGS
            )
        )
        lines.append(
            f"   {'Spearman':<12}{'':>6}{'0.00':>11}"
            + "".join(
                f"{_fmt(_mean([x.spearman[name] for x in r.dates])):>11}" for name in RANKINGS
            )
        )
        lines.append(
            "   The dates share most of their data, so they are not independent observations."
        )
    patterns = sorted(r.followed_patterns)
    lines += [
        "",
        "3. Planted pattern of the games each category listed (latest date)",
        f"   {'':<24}" + "".join(f"{p[:9]:>10}" for p in patterns),
        f"   {'(games with a series)':<24}"
        + "".join(f"{r.followed_patterns[p]:>10}" for p in patterns),
    ]
    for category in CATEGORIES:
        row = r.confusion[category]
        lines.append(
            f"   {TITLES[category]:<24}" + "".join(f"{row.get(p, 0) or '.':>10}" for p in patterns)
        )
    return "\n".join(lines)
