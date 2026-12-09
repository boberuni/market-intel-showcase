"""Categories: turning each game's numbers into labelled, ranked, explained lists.

How it works
------------
* Each category is an explicit rule over :class:`~marketintel.analysis.features.Features`
  (``docs/methodology.md`` section 9). The thresholds come from
  :class:`~marketintel.analysis.params.MethodParams` and are hypotheses, not findings.
* Every category first decides who is **eligible** (has the data the rule needs), then who
  **qualifies**. A game with too little data is absent from the list. It is never placed at
  the bottom.
* Every listed game gets an **explanation**: plain sentences built from its own numbers, each
  tagged with an evidence level (observed, derived, inferred or hypothesis). The category
  label itself is always a hypothesis: "this is a breakout" is our claim, not the data's.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from marketintel.analysis.features import Features
from marketintel.analysis.params import MethodParams
from marketintel.analysis.stats import percentile_ranks
from marketintel.analysis.unusual import LABEL as UNUSUAL_COUNT
from marketintel.analysis.unusual import reasons_for
from marketintel.timeutil import DAY, to_iso

CATEGORIES = (
    "early_signal",
    "rapid_breakout",
    "sustained_growth",
    "small_high_potential",
    "established",
    "declining",
    "resurgence",
)

TITLES = {
    "early_signal": "Early signals",
    "rapid_breakout": "Rapid breakouts",
    "sustained_growth": "Sustained growth",
    "small_high_potential": "Small, high potential",
    "established": "Established",
    "declining": "Declining",
    "resurgence": "Resurgence",
}


def rules(p: MethodParams) -> dict[str, str]:
    """Each category's rule in words, with the thresholds actually in use."""
    return {
        "early_signal": (
            f"Created on Roblox in the last {p.early_max_age_days} days, or first seen by this tool "
            f"in the last {p.early_discovered_days}. The last 24 hours of data are above the 24 "
            f"hours before on matching hours, and average at least {p.early_min_players:.0f} "
            "players. Hourly data only."
        ),
        "rapid_breakout": (
            f"Damped growth G of at least {p.breakout_min_growth:.2f} week over week (slightly "
            f"more than doubling), at least {p.breakout_min_players:.0f} players, growth "
            "speeding up, and no spike detected."
        ),
        "sustained_growth": (
            f"14-day trend of at least {p.slope_threshold * 100:.0f} % a day, up on at least "
            f"{p.up_day_share * 100:.0f} % of days, and neither a spike nor an update bump."
        ),
        "small_high_potential": (
            f"Between {p.small_min_players:.0f} and {p.small_max_players:.0f} players, growing, "
            f"and in the top {p.small_top_share * 100:.0f} % of small tracked games on engagement "
            "measures (players per visit, favourites per visit, likes, inferred session length)."
        ),
        "established": (
            f"At least {p.established_min_players:,.0f} players and a 28-day trend within "
            f"{p.established_max_abs_slope * 100:.1f} % a day of level. A benchmark set, not an "
            "opportunity."
        ),
        "declining": (
            f"14-day trend of {p.slope_threshold * 100:.0f} % a day or more downward, down on "
            "most days."
        ),
        "resurgence": (
            f"Created more than {p.resurgence_min_age_days} days ago, recently under "
            f"{p.resurgence_max_peak_share * 100:.0f} % of a peak recorded at least "
            f"{p.resurgence_min_peak_age_days} days ago, growing (G of at least "
            f"{p.resurgence_min_growth:.2f}) and up for {p.hold_days} days running."
        ),
    }


Line = dict[str, str]  # {"text": ..., "evidence": observed|derived|inferred|hypothesis}


@dataclass(frozen=True)
class Member:
    game_id: int
    category: str
    rank: int
    score: float
    basis: str
    confidence: str
    explanation: list[Line]


@dataclass(frozen=True)
class CategoryResult:
    category: str
    eligible: int
    members: list[Member]


# --------------------------------------------------------------------------- wording


def _n(value: float) -> str:
    return f"{value:,.0f}"


def _pct(log_change: float) -> str:
    """A log change as a signed percentage, e.g. 0.693 -> '+100 %'."""
    return f"{(math.exp(log_change) - 1) * 100:+.0f} %"


def _line(text: str, evidence: str) -> Line:
    return {"text": text, "evidence": evidence}


def _growth_lines(f: Features) -> list[Line]:
    lines: list[Line] = []
    if f.recent_mean is not None and f.baseline_mean is not None:
        unit = "hours" if f.basis == "hour" else "days"
        lines.append(
            _line(
                f"The last 3 complete days averaged {_n(f.recent_mean)} players, against "
                f"{_n(f.baseline_mean)} on the same weekdays a week earlier "
                f"({f.matched_pairs} of {f.matched_possible} {unit} matched).",
                "derived",
            )
        )
    if f.growth is not None and f.recent_mean is not None and f.baseline_mean is not None:
        plain = (
            f"{(f.recent_mean / f.baseline_mean - 1) * 100:+.0f} %"
            if f.baseline_mean > 0
            else "n/a"
        )
        lines.append(
            _line(
                f"Damped growth G = {f.growth:+.2f} (plain change {plain}; damping turns small "
                "games down).",
                "derived",
            )
        )
    if f.growth_relative is not None and f.growth_market is not None:
        lines.append(
            _line(
                f"The market index moved {_pct(f.growth_market)} over the same windows, so "
                f"market-relative growth is {f.growth_relative:+.2f}.",
                "derived",
            )
        )
    return lines


def _trend_lines(f: Features) -> list[Line]:
    lines: list[Line] = []
    if f.slope14 is not None:
        ups = (
            f", up on {f.up_days} of {f.day_changes} day-to-day changes"
            if f.up_days is not None
            else ""
        )
        lines.append(
            _line(f"14-day trend: {_pct(f.slope14)} a day (Theil-Sen slope){ups}.", "derived")
        )
    if f.acceleration is not None:
        direction = "speeding up" if f.acceleration > 0 else "slowing down"
        lines.append(
            _line(
                f"Acceleration {f.acceleration:+.3f}: the last 7 days' trend against the 7 days "
                f"before ({direction}).",
                "derived",
            )
        )
    return lines


def _caveat_lines(f: Features, params: MethodParams) -> list[Line]:
    lines: list[Line] = []
    if UNUSUAL_COUNT in f.labels:
        lines.append(
            _line(
                "Its player count looks unusual, so it may not be made of active players: "
                + " ".join(reasons_for(f))
                + " This cannot tell bots from real players who idle.",
                "hypothesis",
            )
        )
    if f.spike and f.spike_day is not None:
        lines.append(
            _line(
                f"A short burst peaked on {to_iso(f.spike_day)[:10]} and ended: labelled a spike.",
                "hypothesis",
            )
        )
    if f.update_bump and f.update_at is not None:
        lines.append(
            _line(
                f"The rise began within {params.update_window_hours} hours of an update "
                f"({to_iso(f.update_at)[:10]}) and has not yet held {params.hold_days} days: "
                "labelled an update bump. Near an update is not the same as caused by it.",
                "hypothesis",
            )
        )
    elif "unconfirmed" in f.labels:
        lines.append(
            _line(
                f"The rise has held {f.held_days} day(s) so far. Until it holds "
                f"{params.hold_days}, it cannot be told from a spike.",
                "hypothesis",
            )
        )
    if f.spike is None:
        lines.append(
            _line("Too little history to check for spikes; treat with care.", "hypothesis")
        )
    if f.basis == "day":
        lines.append(
            _line(
                "Daily data only (lower resolution): the provider's daily average, not our own "
                "hourly readings.",
                "observed",
            )
        )
    return lines


# --------------------------------------------------------------------------- rules


def _rank(
    category: str,
    chosen: Sequence[tuple[Features, float]],
    explain: Callable[[Features], list[Line]],
) -> list[Member]:
    ordered = sorted(chosen, key=lambda item: (-item[1], item[0].game_id))
    # Every explanation ends by saying what kind of claim the label itself is.
    closing = _line(
        f"Listed under {TITLES[category]}. The label describes the recent past. It is our "
        "claim, not a forecast.",
        "hypothesis",
    )
    return [
        Member(f.game_id, category, i + 1, score, f.basis, f.confidence, [*explain(f), closing])
        for i, (f, score) in enumerate(ordered)
    ]


def classify(
    features: Sequence[Features], params: MethodParams, anchor: int
) -> tuple[dict[str, CategoryResult], dict[int, float]]:
    """Apply every category rule. Returns the lists and each small game's engagement score.

    ``anchor`` is 00:00 UTC of day t, the end of the windows the features were computed on.
    """
    p = params
    results: dict[str, CategoryResult] = {}

    # ---- Early signals: new games, the last 24 h against the 24 h before.
    eligible = [f for f in features if f.early_signal is not None]
    chosen = [
        (f, f.early_signal)
        for f in eligible
        if f.is_new
        and f.early_signal is not None
        and f.early_signal > 0
        and f.early_recent is not None
        and f.early_recent >= p.early_min_players
    ]

    def explain_early(f: Features) -> list[Line]:
        assert f.early_end is not None
        assert f.early_recent is not None
        assert f.early_previous is not None
        assert f.early_signal is not None
        lines = [
            _line(
                f"The 24 hours ending {to_iso(f.early_end)} averaged {_n(f.early_recent)} players "
                f"against {_n(f.early_previous)} the day before, on {f.early_pairs} matched hours.",
                "derived",
            ),
            _line(f"Early signal E = {f.early_signal:+.2f} (damped, day over day).", "derived"),
        ]
        if f.age_days is not None:
            lines.append(_line(f"Created on Roblox {f.age_days:.0f} days ago.", "observed"))
        lines.append(
            _line(
                "A one-day comparison cannot cancel the weekly rhythm: a Saturday measured "
                "against a Friday looks like growth for most games.",
                "hypothesis",
            )
        )
        return lines

    results["early_signal"] = CategoryResult(
        "early_signal", len(eligible), _rank("early_signal", chosen, explain_early)
    )

    # ---- Rapid breakout: roughly doubled week over week, sizeable, accelerating, not a spike.
    eligible = [f for f in features if f.growth is not None and f.acceleration is not None]
    chosen = [
        (f, f.growth)
        for f in eligible
        if f.growth is not None
        and f.growth >= p.breakout_min_growth
        and f.recent_mean is not None
        and f.recent_mean >= p.breakout_min_players
        and f.acceleration is not None
        and f.acceleration > 0
        and not f.spike
    ]
    results["rapid_breakout"] = CategoryResult(
        "rapid_breakout",
        len(eligible),
        _rank(
            "rapid_breakout",
            chosen,
            lambda f: [*_growth_lines(f), *_trend_lines(f), *_caveat_lines(f, p)],
        ),
    )

    # ---- Sustained growth and its mirror image, declining.
    eligible = [f for f in features if f.slope14 is not None and f.up_share is not None]
    rising = [
        (f, f.slope14)
        for f in eligible
        if f.slope14 is not None
        and f.up_share is not None
        and f.slope14 >= p.slope_threshold
        and f.up_share >= p.up_day_share
        and not f.spike
        and not f.update_bump
    ]
    falling = [
        (f, -f.slope14)
        for f in eligible
        if f.slope14 is not None
        and f.up_share is not None
        and f.slope14 <= -p.slope_threshold
        and f.up_share <= 1 - p.up_day_share
    ]

    def explain_trend(f: Features) -> list[Line]:
        return [*_trend_lines(f), *_growth_lines(f), *_caveat_lines(f, p)]

    results["sustained_growth"] = CategoryResult(
        "sustained_growth", len(eligible), _rank("sustained_growth", rising, explain_trend)
    )
    results["declining"] = CategoryResult(
        "declining", len(eligible), _rank("declining", falling, explain_trend)
    )

    # ---- Small, high potential: small games that grow and score well on engagement proxies.
    cohort = [
        f
        for f in features
        if f.growth is not None
        and f.recent_mean is not None
        and p.small_min_players <= f.recent_mean < p.small_max_players
    ]
    engagement = _engagement_scores(cohort) if len(cohort) >= p.small_min_cohort else {}
    cut = None
    if engagement:
        ordered = sorted(engagement.values(), reverse=True)
        cut = ordered[max(0, math.ceil(len(ordered) * p.small_top_share) - 1)]
    small = [
        (f, engagement[f.game_id])
        for f in cohort
        if cut is not None
        and f.game_id in engagement
        and engagement[f.game_id] >= cut
        and f.growth is not None
        and f.growth > 0
    ]

    def explain_small(f: Features) -> list[Line]:
        lines = _growth_lines(f)
        if f.ccu_per_million_visits is not None and f.visits is not None:
            lines.append(
                _line(
                    f"{f.ccu_per_million_visits:,.1f} concurrent players per million lifetime "
                    f"visits ({_n(f.visits)} visits).",
                    "derived",
                )
            )
        if f.favourites_per_1k_visits is not None:
            lines.append(
                _line(f"{f.favourites_per_1k_visits:.2f} favourites per 1,000 visits.", "derived")
            )
        if f.likes_percent is not None:
            lines.append(_line(f"{f.likes_percent:.0f} % likes.", "observed"))
        if f.session_minutes is not None:
            lines.append(
                _line(
                    f"About {f.session_minutes:.0f} minutes per visit, inferred from average "
                    "players and visits per day (assumes a steady state).",
                    "inferred",
                )
            )
        lines.append(
            _line(
                f"Engagement score {engagement[f.game_id]:.2f}: its average position among "
                f"{len(engagement)} small tracked games on the measures above (1 = best).",
                "hypothesis",
            )
        )
        return [*lines, *_caveat_lines(f, p)]

    results["small_high_potential"] = CategoryResult(
        "small_high_potential",
        len(engagement),
        _rank("small_high_potential", small, explain_small),
    )

    # ---- Established: large and level. A benchmark set, not an opportunity.
    eligible = [f for f in features if f.slope28 is not None and f.recent_mean is not None]
    chosen = [
        (f, f.recent_mean)
        for f in eligible
        if f.recent_mean is not None
        and f.slope28 is not None
        and f.recent_mean >= p.established_min_players
        and abs(f.slope28) <= p.established_max_abs_slope
    ]

    def explain_established(f: Features) -> list[Line]:
        assert f.slope28 is not None
        return [
            *_growth_lines(f)[:1],
            _line(f"28-day trend: {_pct(f.slope28)} a day, close to level.", "derived"),
            *_caveat_lines(f, p),
        ]

    results["established"] = CategoryResult(
        "established", len(eligible), _rank("established", chosen, explain_established)
    )

    # ---- Resurgence: an old game, well below a peak it set a while ago, growing and holding.
    # The peak must be old: a game that is setting its all-time peak this week is always "well
    # below its peak" a week earlier, and that is a breakout, not a comeback.
    eligible = [
        f
        for f in features
        if f.growth is not None
        and f.valid_days >= p.min_days_long
        and f.age_days is not None
        and f.all_time_peak is not None
        and f.all_time_peak_on is not None
    ]
    chosen = [
        (f, f.growth)
        for f in eligible
        if f.growth is not None
        and f.age_days is not None
        and f.all_time_peak is not None
        and f.baseline_mean is not None
        and f.all_time_peak_on is not None
        and f.age_days > p.resurgence_min_age_days
        and f.all_time_peak_on <= anchor - p.resurgence_min_peak_age_days * DAY
        and f.baseline_mean < p.resurgence_max_peak_share * f.all_time_peak
        and f.growth >= p.resurgence_min_growth
        and f.held_days >= p.hold_days
        and not f.spike
    ]

    def explain_resurgence(f: Features) -> list[Line]:
        assert f.age_days is not None
        assert f.all_time_peak is not None
        return [
            _line(
                f"Created {f.age_days / 365:.1f} years ago; the provider's recorded peak is "
                f"{_n(f.all_time_peak)} players on {to_iso(f.all_time_peak_on)[:10]} "
                "(only since it began tracking).",
                "observed",
            ),
            *_growth_lines(f),
            _line(
                f"Up on the same weekday a week earlier for {f.held_days} days running.",
                "derived",
            ),
            *_caveat_lines(f, p),
        ]

    results["resurgence"] = CategoryResult(
        "resurgence", len(eligible), _rank("resurgence", chosen, explain_resurgence)
    )
    return results, engagement


def _engagement_scores(cohort: Sequence[Features]) -> dict[int, float]:
    """Average position (0 to 1) of each game within the cohort, over the proxies it has.

    Each proxy is turned into a position within the group first, so that measures with
    different units can be averaged. A game needs at least two proxies to be scored.
    """
    getters: tuple[Callable[[Features], float | None], ...] = (
        lambda f: f.ccu_per_million_visits,
        lambda f: f.favourites_per_1k_visits,
        lambda f: f.likes_percent,
        lambda f: f.session_minutes,
    )
    positions: dict[int, list[float]] = {}
    for get in getters:
        have = [(f.game_id, v) for f in cohort if (v := get(f)) is not None]
        for (game_id, _), position in zip(
            have, percentile_ranks([v for _, v in have]), strict=True
        ):
            positions.setdefault(game_id, []).append(position)
    return {g: sum(ps) / len(ps) for g, ps in positions.items() if len(ps) >= 2}
