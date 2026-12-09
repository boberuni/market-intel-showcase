"""The trend maths, checked against the worked examples in docs/methodology.md."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from marketintel.analysis.market import Snapshot, compute_index, market_growth
from marketintel.analysis.params import MethodParams
from marketintel.analysis.stats import (
    damped_growth,
    mad,
    percentile_ranks,
    precision_at_k,
    robust_z,
    signed_log,
    spearman,
    theil_sen,
)
from marketintel.analysis.windows import (
    daily_from_hours,
    early_signal,
    matched_days,
    matched_hours,
)
from marketintel.config import ConfigError, load_settings
from marketintel.timeutil import DAY, HOUR

from ..conftest import START  # a Monday, 00:00 UTC

# ----------------------------------------------------------------------------- section 7 maths


def test_damped_growth_matches_the_documented_table() -> None:
    assert damped_growth(50, 5, 100) == pytest.approx(0.357, abs=1e-3)
    assert damped_growth(2000, 1000, 100) == pytest.approx(0.647, abs=1e-3)
    assert damped_growth(1000, 2000, 100) == pytest.approx(-0.647, abs=1e-3)  # exact mirror
    assert damped_growth(700, 700, 100) == 0
    assert damped_growth(0, 0, 100) == 0  # defined at zero
    # A tiny game going x10 must rank below a large game doubling.
    assert damped_growth(50, 5, 100) < damped_growth(2000, 1000, 100)


def test_signed_log_matches_the_documented_table() -> None:
    assert signed_log(45) == pytest.approx(1.66, abs=0.01)
    assert signed_log(1000) == pytest.approx(3.00, abs=0.01)
    assert signed_log(-300) == pytest.approx(-2.48, abs=0.01)
    assert signed_log(0) == 0


def test_theil_sen_ignores_a_one_day_spike() -> None:
    ccu = [100, 120, 140, 900, 180]  # day 4 is a spike
    points = [(float(i + 1), math.log(v + 100)) for i, v in enumerate(ccu)]
    assert theil_sen(points) == pytest.approx(0.089, abs=1e-3)
    assert theil_sen([(1.0, 5.0)]) is None
    assert theil_sen([]) is None


def test_robust_z_is_not_fooled_by_the_spike_it_measures() -> None:
    values = [200, 210, 190, 205, 195, 200, 600]
    assert mad(values) == 5
    assert robust_z(600, values) == pytest.approx(54, abs=0.5)
    assert robust_z(210, values) == pytest.approx(1.3, abs=0.1)
    assert robust_z(5, [3, 3, 3, 3]) is None  # no spread: undefined, not zero
    assert robust_z(3.1, [3, 3, 3, 3], scale_floor=0.05) == pytest.approx(2.0)
    assert mad([]) is None


def test_spearman_and_precision_examples() -> None:
    assert spearman([5, 4, 3, 2, 1], [4, 5, 3, 1, 2]) == pytest.approx(0.8)
    assert spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 1, 1], [1, 2, 3]) is None
    assert spearman([1], [1]) is None
    assert precision_at_k([True] * 7 + [False] * 13 + [True] * 5, 20) == pytest.approx(0.35)
    assert precision_at_k([], 20) is None


def test_percentile_ranks_handle_ties() -> None:
    assert percentile_ranks([10, 30, 20]) == [0.0, 1.0, 0.5]
    assert percentile_ranks([5, 5]) == [0.5, 0.5]
    assert percentile_ranks([7]) == [0.5]


# ----------------------------------------------------------------------------- sections 4-6 windows


def _flat_week(start: int, days: int) -> dict[int, float]:
    """A game with a level audience: 1,000 on weekdays, 1,150 at weekends (START is a Monday)."""
    out: dict[int, float] = {}
    for t in range(start, start + days * DAY, HOUR):
        weekday = ((t - START) // DAY) % 7
        out[t] = 1150.0 if weekday >= 5 else 1000.0
    return out


def test_same_weekday_windows_cancel_the_weekly_rhythm() -> None:
    hours = _flat_week(START, 21)
    anchor = START + 14 * DAY  # a Monday: R is Fri, Sat, Sun
    w = matched_hours(hours, anchor)
    assert w is not None and w.pairs == 72 and w.share == 1.0
    assert w.recent == pytest.approx(1100) and w.baseline == pytest.approx(1100)
    assert damped_growth(w.recent, w.baseline, 100) == 0
    # The naive "last 3 days vs the 3 before" would have shown +10 %.
    naive_recent = sum(hours[t] for t in range(anchor - 3 * DAY, anchor, HOUR)) / 72
    naive_before = sum(hours[t] for t in range(anchor - 6 * DAY, anchor - 3 * DAY, HOUR)) / 72
    assert naive_recent / naive_before == pytest.approx(1.10)


def test_matched_slots_ignore_hours_missing_on_one_side() -> None:
    hours: dict[int, float] = {}
    for t in range(START, START + 14 * DAY, HOUR):
        hours[t] = 50.0 if (t % DAY) // HOUR < 6 else 150.0  # quiet nights
    anchor = START + 14 * DAY
    for night_hour in range(4):  # lose 4 night hours of one recent day
        del hours[anchor - DAY + night_hour * HOUR]
    w = matched_hours(hours, anchor)
    assert w is not None and w.pairs == 68
    assert w.recent == pytest.approx(w.baseline)  # no fake growth from the missing hours
    assert matched_hours({}, anchor) is None


def test_a_day_needs_18_of_24_hours() -> None:
    hours = {START + h * HOUR: 100.0 for h in range(17)}
    hours.update({START + DAY + h * HOUR: 200.0 for h in range(18)})
    assert daily_from_hours(hours, 18) == {START + DAY: 200.0}


def test_matched_days_pair_each_day_with_a_week_earlier() -> None:
    days = {START + i * DAY: 100.0 + i for i in range(14)}
    anchor = START + 14 * DAY
    w = matched_days(days, anchor)
    assert w is not None and (w.pairs, w.possible) == (3, 3)
    assert w.recent - w.baseline == pytest.approx(7)
    del days[anchor - 9 * DAY]
    w = matched_days(days, anchor)
    assert w is not None and w.pairs == 2 and w.share == pytest.approx(2 / 3)
    assert matched_days({}, anchor) is None


def test_early_signal_needs_48_hours_and_18_matched_hours() -> None:
    two_days = {START + h * HOUR: 120.0 if h < 24 else 180.0 for h in range(48)}
    e = early_signal(two_days, min_span_hours=48, min_pairs=18)
    assert e is not None and e.pairs == 24 and e.end == START + 48 * HOUR
    assert damped_growth(e.recent, e.previous, 100) == pytest.approx(math.log(280 / 220))
    short = {t: v for t, v in two_days.items() if t >= START + 2 * HOUR}
    assert early_signal(short, min_span_hours=48, min_pairs=18) is None  # only 46 hours held
    gappy = {t: v for t, v in two_days.items() if not START + 30 * HOUR <= t < START + 37 * HOUR}
    assert early_signal(gappy, min_span_hours=48, min_pairs=18) is None  # 17 matched hours
    assert early_signal({}, min_span_hours=48, min_pairs=18) is None


# ----------------------------------------------------------------------------- section 7.7 index


def _snap(day: int, players: dict[int, int], hour: int = 12) -> Snapshot:
    return Snapshot(START + day * DAY + hour * HOUR, players)


def test_market_index_matches_the_documented_example() -> None:
    a, b, c, d, e = 1, 2, 3, 4, 5
    index = compute_index(
        [
            _snap(0, {a: 50_000, b: 30_000, c: 20_000, d: 5_000}),
            _snap(1, {a: 55_000, b: 30_000, c: 19_000, e: 12_000}),  # D leaves, E enters
            _snap(2, {a: 57_000, b: 29_000, c: 19_000, e: 13_000}),
        ]
    )
    assert index[START].index_value == 100 and index[START].link is None
    assert index[START + DAY].index_value == pytest.approx(104.0)
    assert index[START + DAY].panel_games == 3
    assert index[START + 2 * DAY].index_value == pytest.approx(105.8, abs=0.05)
    assert len({p.segment for p in index.values()}) == 1


def test_a_missing_day_breaks_the_chain_instead_of_being_guessed() -> None:
    days = [d for d in range(14) if d != 6]
    index = compute_index([_snap(d, {1: 1000 + 10 * d, 2: 500}) for d in days])
    assert START + 6 * DAY not in index
    assert index[START + 5 * DAY].segment != index[START + 7 * DAY].segment
    assert index[START + 7 * DAY].index_value == 100
    # Windows that straddle the break have no market growth...
    assert market_growth(index, START + 14 * DAY) is None
    # ...and an unbroken stretch does.
    whole = compute_index([_snap(d, {1: 1000 + 10 * d, 2: 500}) for d in range(14)])
    g = market_growth(whole, START + 14 * DAY)
    assert g is not None and g > 0


def test_snapshots_at_different_hours_are_not_compared() -> None:
    index = compute_index([_snap(0, {1: 100}, hour=3), _snap(1, {1: 900}, hour=15)])
    assert index[START + DAY].link is None  # a night reading vs an afternoon reading: no link
    assert index[START + DAY].segment != index[START].segment


# ----------------------------------------------------------------------------- settings


def test_method_settings_are_validated(tmp_path: Path) -> None:
    assert MethodParams.from_mapping({"k": 50, "version": "x"}).k == 50.0
    with pytest.raises(ValueError, match="unknown"):
        MethodParams.from_mapping({"slope_treshold": 0.02})  # a typo must not pass silently
    with pytest.raises(ValueError, match="number"):
        MethodParams.from_mapping({"k": "big"})
    with pytest.raises(ValueError, match="whole number"):
        MethodParams.from_mapping({"hold_days": 2.5})
    with pytest.raises(ValueError, match="text"):
        MethodParams.from_mapping({"version": 3})
    with pytest.raises(ValueError, match="positive"):
        MethodParams.from_mapping({"k": 0})
    with pytest.raises(ValueError, match="min_matched_share"):
        MethodParams.from_mapping({"min_matched_share": 1.5})

    bad = tmp_path / "bad.toml"
    bad.write_text("[method]\nnot_a_setting = 1\n")
    with pytest.raises(ConfigError, match="unknown"):
        load_settings(bad, load_env_file=False)
    assert load_settings(load_env_file=False).method.version == MethodParams().version
