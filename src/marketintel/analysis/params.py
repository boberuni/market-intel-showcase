"""Every threshold and weight of the trend method, in one typed place.

How it works
------------
* The defaults below are the starting values from ``docs/methodology.md``. **They are
  hypotheses chosen by judgment, not findings.** ``config/settings.toml`` (section ``[method]``)
  can override any of them.
* ``version`` names the rule set. Every score run stores the version and the full set of values
  it used, so a result can always be traced back to the rules that produced it. Change a value,
  change the version.
* An unknown key in the settings file is an error, so a typo cannot silently leave a default in
  place.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MethodParams:
    version: str = "2026.12-3"

    # --- growth (methodology 7.1) and data sufficiency (4, 5.3, 6)
    k: float = 100.0  # damping constant, in players
    valid_day_min_hours: int = 18  # an hourly day counts with at least this many of 24 buckets
    min_matched_share: float = 0.75  # R-vs-B needs this share of slot pairs (54 of 72 hours)
    history_lookback_days: int = 35  # how far back "valid days held" is counted
    window_min_valid_share: float = 0.78  # 11 of 14 days, 22 of 28 days
    min_days_growth: int = 10
    min_days_trend: int = 14
    min_days_long: int = 28
    anchor_min_fresh_share: float = 0.8  # see engine.choose_anchor

    # --- early signal (5.2, 7.6)
    early_min_span_hours: int = 48
    early_min_matched_hours: int = 18
    early_min_players: float = 30.0
    early_max_age_days: int = 45
    early_discovered_days: int = 7
    early_max_lag_hours: int = 48  # ignore an early signal older than this

    # --- category rules (9)
    breakout_min_growth: float = math.log(2)
    breakout_min_players: float = 300.0
    slope_threshold: float = 0.02  # per day, on ln(daily + k): about +2 % a day
    up_day_share: float = 0.64  # 9 of 14
    small_min_players: float = 30.0
    small_max_players: float = 300.0
    small_min_cohort: int = 8  # fewer small games than this: no quartile is computed
    small_top_share: float = 0.25  # "top quartile"
    established_min_players: float = 2000.0
    established_max_abs_slope: float = 0.005
    resurgence_min_age_days: int = 365
    resurgence_max_peak_share: float = 0.5  # baseline must be below half the all-time peak
    resurgence_min_growth: float = 0.25
    resurgence_min_peak_age_days: int = 30  # a peak being set right now is not a comeback

    # --- spikes, held growth, update bumps (7.4, 8)
    spike_z: float = 6.0
    elevated_z: float = 3.5
    z_scale_floor: float = 0.05  # week-over-week moves under ~5 % are never "unusual"
    spike_max_run_days: int = 5
    held_min_change: float = (
        0.10  # a day "holds" if it is ~10 % above the same weekday a week before
    )
    hold_days: int = 5
    update_window_hours: int = 72

    # --- ranking weights for the momentum score (hypotheses, validated in analysis/validate.py)
    weight_growth: float = 0.5
    weight_slope: float = 0.5
    spike_penalty: float = 0.25
    update_bump_penalty: float = 0.5

    # --- tag-level demand (Phase 3)
    tag_min_games: int = 5  # a tag carried by fewer tracked games is not reported
    tag_min_scored: int = 3  # fewer games with a growth figure: no growth for the tag

    # --- player counts that look unusual (methodology 16): bots, or idle players
    unusual_min_players: float = 100.0  # smaller games are not checked: they cannot distort a total
    flat_full_day_hours: int = 22  # a day is judged for flatness with this many of 24 hours
    flat_window_days: int = 7  # look at full days in this many days before the anchor
    flat_min_days: int = 3  # need this many full days before calling a count flat
    flat_min_ratio: float = 0.8  # "flat": the quietest hour holds 80 % of the busiest, typically
    # players x 1440 / visits a day at or above this. About six times the typical tracked game:
    # on 2026-12-08 the median of 368 live games was 14 minutes and the 99th percentile 56.
    long_session_minutes: float = 90.0
    few_favourites_ratio: float = 0.1  # favourites per visit under a tenth of the typical game
    few_favourites_min_visits: int = 100_000  # too few visits: the ratio is noise
    few_favourites_min_cohort: int = 20  # fewer games to compare with: no "typical" is computed
    few_votes_ratio: float = 0.1  # likes + dislikes per visit under a tenth of the typical game

    # --- the Games to Watch journal (Phase 3): what counts as "grew" and "fell"
    journal_grow_ratio: float = 1.2
    journal_fall_ratio: float = 0.8
    journal_grace_days: int = 3  # days after the due date before giving up on missing data
    journal_model_band: float = 0.10  # momentum beyond +/- this is read as the method's own call

    # --- housekeeping
    keep_score_runs: int = 30  # per-game score rows are kept for this many runs
    refresh_minutes: int = 360  # `mi collect` recomputes scores when the last run is older

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> MethodParams:
        """Build from the ``[method]`` table of the settings file, validating names and types."""
        fields = {f.name: f for f in dataclasses.fields(cls)}
        unknown = sorted(set(raw) - set(fields))
        if unknown:
            raise ValueError(f"unknown [method] setting(s): {', '.join(unknown)}")
        values: dict[str, Any] = {}
        for name, value in raw.items():
            default = getattr(cls, name)
            if isinstance(default, str):
                if not isinstance(value, str):
                    raise ValueError(f"method.{name} must be text")
                values[name] = value
            elif isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"method.{name} must be a number, got {value!r}")
            elif isinstance(default, int):
                if int(value) != value:
                    raise ValueError(f"method.{name} must be a whole number, got {value!r}")
                values[name] = int(value)
            else:
                values[name] = float(value)
        params = cls(**values)
        if params.k <= 0:
            raise ValueError("method.k must be positive")
        if not 0 < params.min_matched_share <= 1:
            raise ValueError("method.min_matched_share must be in (0, 1]")
        return params

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)
