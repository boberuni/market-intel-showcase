"""Per-game numbers: everything the categories are decided from.

How it works
------------
:func:`compute_features` takes one game's stored data (:class:`GameInputs`) and returns one
:class:`Features` record. It does no database access, so it can be run on stored data, on data
"as known at" an earlier time, or on hand-made series in tests.

The steps follow ``docs/methodology.md``:

1. **Daily values** on one *basis* per game: hourly buckets rolled up into days (a day needs 18
   of 24 hours), or the provider's own daily points for games followed at daily resolution.
   The two are never mixed within one game.
2. **Growth** ``G``: the recent window R against the baseline window B, on matched slots.
3. **Trend**: Theil-Sen slope over 14 and 28 days, share of up-days, acceleration.
4. **Week-over-week changes** ``x(d) = ln((day d + k) / (day d-7 + k))``. Comparing a day with
   the same weekday a week earlier removes the weekend rhythm, which would otherwise make every
   Saturday look like a spike. Spikes and "held" growth are read from these.
5. **Early signal** for games too new for anything else.
6. **Engagement proxies** from visit, favourite and like counters.

Anything that cannot be computed from the data held is ``None``. ``None`` never means zero.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from marketintel.analysis.market import IndexPoint, market_growth
from marketintel.analysis.params import MethodParams
from marketintel.analysis.stats import damped_growth, robust_z, signed_log, theil_sen
from marketintel.analysis.windows import (
    WEEK,
    daily_from_hours,
    early_signal,
    matched_days,
    matched_hours,
)
from marketintel.timeutil import DAY, HOUR

Basis = Literal["hour", "day"]
Confidence = Literal["high", "medium", "low"]


@dataclass(frozen=True)
class StatInputs:
    """Latest counters for a game, plus an older visit count to work out visits per day."""

    visits: int | None = None
    visits_at: int | None = None
    visits_earlier: int | None = None
    visits_earlier_at: int | None = None
    favourites: int | None = None
    likes_percent: float | None = None
    all_time_peak: int | None = None
    all_time_peak_on: int | None = None  # the day that peak was recorded
    votes: int | None = None  # likes + dislikes


@dataclass(frozen=True)
class GameInputs:
    game_id: int
    hours: Mapping[int, float]  # hourly buckets: bucket_start -> average players
    vendor_days: Mapping[int, float]  # the provider's own daily points
    first_discovered_at: int
    created_on_roblox: int | None = None
    updates: Sequence[int] = ()  # times the game is known to have been updated
    stats: StatInputs = field(default_factory=StatInputs)


@dataclass(frozen=True)
class Features:
    game_id: int
    basis: Basis
    valid_days: int  # valid days held in the look-back period
    last_day: int | None  # the newest valid day
    last_day_mean: float | None

    # growth: R against B on matched slots
    recent_mean: float | None
    baseline_mean: float | None
    matched_pairs: int
    matched_possible: int
    matched_share: float | None
    growth: float | None  # G
    growth_market: float | None  # the market's own G over the same windows
    growth_relative: float | None  # G - G_market
    abs_change: float | None  # R - B, in players
    abs_change_score: float | None  # signed log of that
    naive_change_7d: (
        float | None
    )  # plain last-7-days vs previous-7-days change (a baseline to beat)

    # trend
    slope14: float | None
    up_share: float | None
    up_days: int | None
    day_changes: int | None
    slope28: float | None
    acceleration: float | None

    # week-over-week behaviour
    held_days: int  # most recent days in a row that were above the same weekday a week before
    spike: bool | None  # None: too little history to check
    spike_day: int | None
    spike_z: float | None
    update_at: int | None  # the newest update we know of
    update_bump: bool

    # early signal
    early_signal: float | None  # E
    early_recent: float | None
    early_previous: float | None
    early_pairs: int | None
    early_end: int | None
    early_relative: float | None
    is_new: bool
    age_days: float | None
    discovered_days: float

    # engagement proxies
    visits: int | None
    visits_per_day: float | None
    favourites: int | None
    likes_percent: float | None
    all_time_peak: int | None
    all_time_peak_on: int | None
    ccu_per_million_visits: float | None
    favourites_per_1k_visits: float | None
    session_minutes: float | None

    momentum: float | None
    labels: tuple[str, ...]
    confidence: Confidence

    # Is the player count believable? Filled in afterwards by analysis/unusual.py, because one
    # of the signs compares a game with all the others.
    swing_ratio: float | None = None  # quietest hour / busiest hour, on the typical full day
    swing_days: int = 0  # full days that ratio was taken over
    # "flat_day", "long_sessions", "few_favourites", "few_votes"
    count_signs: tuple[str, ...] = ()
    votes_per_1k_visits: float | None = None  # likes + dislikes per 1,000 visits

    def components(self) -> dict[str, Any]:
        """Everything, as plain JSON-ready values (stored with each score)."""
        return asdict(self)


def _needed(n: int, share: float) -> int:
    return math.ceil(n * share - 1e-9)


def _window_slope(
    days: Mapping[int, float], start: int, n: int, params: MethodParams
) -> float | None:
    """Theil-Sen slope of ``ln(daily + k)`` over ``n`` days from ``start``, if enough are valid."""
    points = [
        (float(i), math.log(days[start + i * DAY] + params.k))
        for i in range(n)
        if start + i * DAY in days
    ]
    if len(points) < _needed(n, params.window_min_valid_share):
        return None
    return theil_sen(points)


def _week_over_week(days: Mapping[int, float], k: float) -> dict[int, float]:
    return {
        d: math.log((v + k) / (days[d - WEEK] + k)) for d, v in days.items() if d - WEEK in days
    }


def _held_days(wow: Mapping[int, float], anchor: int, min_change: float) -> int:
    """How many of the most recent days in a row were up on the same weekday a week earlier."""
    n = 0
    day = anchor - DAY
    while wow.get(day, -math.inf) >= min_change:
        n += 1
        day -= DAY
    return n


def find_spike(
    wow: Mapping[int, float], anchor: int, params: MethodParams
) -> tuple[bool | None, int | None, float | None]:
    """Look for a short burst that has already ended. Returns (spike?, peak day, peak z).

    A day is *elevated* when its week-over-week change is far above the game's usual one
    (robust z-score). A run of elevated days is a **spike** if it peaked high, lasted at most
    ``spike_max_run_days`` and is over. A jump that is still going is not called a spike yet:
    until later days exist, the two cannot be told apart.
    """
    if len(wow) < 10:
        return None, None, None
    usual = list(wow.values())
    run: list[tuple[int, float]] = []
    runs: list[list[tuple[int, float]]] = []
    for day in sorted(wow):
        z = robust_z(wow[day], usual, scale_floor=params.z_scale_floor)
        elevated = z is not None and z >= params.elevated_z
        if run and (not elevated or day != run[-1][0] + DAY):
            runs.append(run)
            run = []
        if elevated and z is not None:
            run.append((day, z))
    if run:
        runs.append(run)
    for candidate in reversed(runs):
        peak_day, peak_z = max(candidate, key=lambda item: item[1])
        ended = candidate[-1][0] < anchor - DAY
        recent = candidate[-1][0] >= anchor - 14 * DAY
        if (
            ended
            and recent
            and peak_z >= params.spike_z
            and len(candidate) <= params.spike_max_run_days
        ):
            return True, peak_day, peak_z
    return False, None, None


def compute_features(
    inputs: GameInputs,
    *,
    anchor: int,
    now: int,
    params: MethodParams,
    index: Mapping[int, IndexPoint],
    bootstrap_until: int,
) -> Features:
    """All numbers for one game.

    ``anchor`` is 00:00 UTC of "day t": the windows end there. ``now`` is the data cut-off.
    ``bootstrap_until`` is the end of the database's first week: games found before it were all
    "new to us" only because the database was empty, so that does not count as a discovery.
    """
    k = params.k
    lookback_start = anchor - (params.history_lookback_days + 7) * DAY

    # 1. Daily values on one basis.
    hour_days = {
        d: v
        for d, v in daily_from_hours(inputs.hours, params.valid_day_min_hours).items()
        if lookback_start <= d < anchor
    }
    vendor_days = {d: v for d, v in inputs.vendor_days.items() if lookback_start <= d < anchor}
    recent_edge = anchor - 14 * DAY
    hourly_recent = sum(1 for d in hour_days if d >= recent_edge)
    daily_recent = sum(1 for d in vendor_days if d >= recent_edge)
    basis: Basis = "hour" if (hourly_recent >= daily_recent and inputs.hours) else "day"
    if basis == "day" and not vendor_days:
        basis = "hour"
    days = hour_days if basis == "hour" else vendor_days
    valid_days = sum(1 for d in days if d >= anchor - params.history_lookback_days * DAY)
    last_day = max(days) if days else None

    # 2. Growth on matched slots.
    windows = matched_hours(inputs.hours, anchor) if basis == "hour" else matched_days(days, anchor)
    growth = abs_change = None
    if (
        windows is not None
        and windows.share >= params.min_matched_share
        and valid_days >= params.min_days_growth
    ):
        growth = damped_growth(windows.recent, windows.baseline, k)
        abs_change = windows.recent - windows.baseline
    growth_market = market_growth(index, anchor)
    growth_relative = (
        growth - growth_market if growth is not None and growth_market is not None else None
    )

    last7 = [days[d] for i in range(1, 8) if (d := anchor - i * DAY) in days]
    prior7 = [days[d] for i in range(8, 15) if (d := anchor - i * DAY) in days]
    naive = None
    if len(last7) >= 5 and len(prior7) >= 5 and sum(prior7) > 0:
        naive = (sum(last7) / len(last7)) / (sum(prior7) / len(prior7)) - 1.0

    # 3. Trend.
    enough_for_trend = valid_days >= params.min_days_trend
    slope14 = _window_slope(days, anchor - 14 * DAY, 14, params) if enough_for_trend else None
    slope28 = (
        _window_slope(days, anchor - 28 * DAY, 28, params)
        if valid_days >= params.min_days_long
        else None
    )
    up_days = day_changes = None
    up_share = None
    acceleration = None
    if slope14 is not None:
        changes = [
            days[d] > days[d - DAY]
            for i in range(1, 14)
            if (d := anchor - i * DAY) in days and d - DAY in days
        ]
        if len(changes) >= 8:
            up_days, day_changes = sum(changes), len(changes)
            up_share = up_days / day_changes
        late_slope = _window_slope(days, anchor - 7 * DAY, 7, params)
        early_slope = _window_slope(days, anchor - 14 * DAY, 7, params)
        if late_slope is not None and early_slope is not None:
            acceleration = late_slope - early_slope

    # 4. Week-over-week behaviour: held growth, spikes, update bumps.
    wow = _week_over_week(days, k)
    held = _held_days(wow, anchor, params.held_min_change)
    spike, spike_day, spike_z = find_spike(wow, anchor, params)
    known_updates = sorted(u for u in inputs.updates if u <= now)
    update_at = known_updates[-1] if known_updates else None
    update_bump = False
    if growth is not None and growth > params.held_min_change and 1 <= held < params.hold_days:
        onset = anchor - held * DAY  # first day of the current run of "up" days
        window = params.update_window_hours * HOUR
        update_bump = any(onset - window <= u < onset + DAY for u in known_updates)

    # 5. Early signal (hourly data only).
    age_days = (
        (now - inputs.created_on_roblox) / DAY if inputs.created_on_roblox is not None else None
    )
    discovered_days = (now - inputs.first_discovered_at) / DAY
    is_new = (age_days is not None and age_days <= params.early_max_age_days) or (
        discovered_days <= params.early_discovered_days
        and inputs.first_discovered_at > bootstrap_until
    )
    early = early_signal(
        inputs.hours,
        min_span_hours=params.early_min_span_hours,
        min_pairs=params.early_min_matched_hours,
    )
    if early is not None and now - early.end > params.early_max_lag_hours * HOUR:
        early = None  # too old to be called "the last 24 hours"
    early_value = damped_growth(early.recent, early.previous, k) if early is not None else None
    early_relative = None
    if early is not None and early_value is not None:
        market_day = index.get((early.end - 12 * HOUR) // DAY * DAY)
        if market_day is not None and market_day.link is not None:
            early_relative = early_value - math.log(market_day.link)

    # 6. Engagement proxies.
    s = inputs.stats
    size = windows.recent if windows is not None else (days[last_day] if last_day else None)
    visits_per_day = None
    if (
        s.visits is not None
        and s.visits_earlier is not None
        and s.visits_at is not None
        and s.visits_earlier_at is not None
        and s.visits_at - s.visits_earlier_at >= 20 * HOUR
        and s.visits > s.visits_earlier
    ):
        visits_per_day = (s.visits - s.visits_earlier) / ((s.visits_at - s.visits_earlier_at) / DAY)
    visits = s.visits if s.visits is not None and s.visits > 0 else None
    ccu_per_million = size / visits * 1e6 if size is not None and visits else None
    fav_per_1k = s.favourites / visits * 1000 if s.favourites is not None and visits else None
    votes_per_1k = s.votes / visits * 1000 if s.votes is not None and visits else None
    session = size * 1440 / visits_per_day if size is not None and visits_per_day else None

    # 7. Momentum score, labels and confidence.
    terms = [
        (params.weight_growth, growth),
        (params.weight_slope, None if slope14 is None else 7 * slope14),  # per week, like G
    ]
    used = [(w, v) for w, v in terms if v is not None and w > 0]
    momentum = sum(w * v for w, v in used) / sum(w for w, _ in used) if used else None
    if momentum is not None and momentum > 0:
        if spike:
            momentum *= params.spike_penalty
        elif update_bump:
            momentum *= params.update_bump_penalty

    labels: list[str] = []
    if spike:
        labels.append("spike")
    if update_bump:
        labels.append("update_bump")
    if growth is not None and growth > params.held_min_change and held < params.hold_days:
        labels.append("unconfirmed")  # the rise has not yet held for hold_days
    if basis == "day":
        labels.append("lower_resolution")
    if is_new:
        labels.append("new")

    confidence: Confidence
    if basis == "day" or spike is None or growth is None:
        confidence = "low"
    elif windows is not None and windows.share >= 0.9 and valid_days >= params.min_days_trend:
        confidence = "high"
    else:
        confidence = "medium"

    return Features(
        game_id=inputs.game_id,
        basis=basis,
        valid_days=valid_days,
        last_day=last_day,
        last_day_mean=days[last_day] if last_day is not None else None,
        recent_mean=windows.recent if windows else None,
        baseline_mean=windows.baseline if windows else None,
        matched_pairs=windows.pairs if windows else 0,
        matched_possible=windows.possible if windows else (72 if basis == "hour" else 3),
        matched_share=windows.share if windows else None,
        growth=growth,
        growth_market=growth_market,
        growth_relative=growth_relative,
        abs_change=abs_change,
        abs_change_score=signed_log(abs_change) if abs_change is not None else None,
        naive_change_7d=naive,
        slope14=slope14,
        up_share=up_share,
        up_days=up_days,
        day_changes=day_changes,
        slope28=slope28,
        acceleration=acceleration,
        held_days=held,
        spike=spike,
        spike_day=spike_day,
        spike_z=spike_z,
        update_at=update_at,
        update_bump=update_bump,
        early_signal=early_value,
        early_recent=early.recent if early else None,
        early_previous=early.previous if early else None,
        early_pairs=early.pairs if early else None,
        early_end=early.end if early else None,
        early_relative=early_relative,
        is_new=is_new,
        age_days=age_days,
        discovered_days=discovered_days,
        visits=s.visits,
        visits_per_day=visits_per_day,
        favourites=s.favourites,
        likes_percent=s.likes_percent,
        all_time_peak=s.all_time_peak,
        all_time_peak_on=s.all_time_peak_on,
        ccu_per_million_visits=ccu_per_million,
        favourites_per_1k_visits=fav_per_1k,
        session_minutes=session,
        momentum=momentum,
        labels=tuple(labels),
        confidence=confidence,
        votes_per_1k_visits=votes_per_1k,
    )
