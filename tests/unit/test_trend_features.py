"""Per-game features and category rules, on hand-made series with known shapes.

Each series has the same daily and weekend rhythm a real game has, so these tests also show
that the rhythm alone never lands a game in a category.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import pytest

from marketintel.analysis.categories import CATEGORIES, classify
from marketintel.analysis.features import (
    Features,
    GameInputs,
    StatInputs,
    compute_features,
    find_spike,
)
from marketintel.analysis.params import MethodParams
from marketintel.timeutil import DAY, HOUR

from ..conftest import START

P = MethodParams()
ANCHOR = START + 40 * DAY  # "today" starts here; series cover the 40 days before
NOW = ANCHOR + 2 * HOUR
OLD = START - 400 * DAY  # a discovery date long before the bootstrap week ended


def _rhythm(t: int) -> float:
    hour = (t % DAY) / HOUR
    weekend = 1.15 if ((t - START) // DAY) % 7 >= 5 else 1.0
    return (1 + 0.35 * math.cos(2 * math.pi * (hour - 20) / 24)) * weekend


def hourly(level: Callable[[float], float], *, days: int = 40) -> dict[int, float]:
    """Hourly series for the ``days`` before ANCHOR. ``level(d)``: d = days relative to ANCHOR."""
    return {
        t: level((t - ANCHOR) / DAY) * _rhythm(t) for t in range(ANCHOR - days * DAY, ANCHOR, HOUR)
    }


def features(
    hours: dict[int, float] | None = None,
    *,
    vendor_days: dict[int, float] | None = None,
    game_id: int = 1,
    now: int = NOW,
    bootstrap_until: int = START - 300 * DAY,
    discovered: int = OLD,
    created: int | None = None,
    updates: tuple[int, ...] = (),
    stats: StatInputs | None = None,
) -> Features:
    return compute_features(
        GameInputs(
            game_id=game_id,
            hours=hours or {},
            vendor_days=vendor_days or {},
            first_discovered_at=discovered,
            created_on_roblox=created,
            updates=updates,
            stats=stats or StatInputs(),
        ),
        anchor=ANCHOR,
        now=now,
        params=P,
        index={},
        bootstrap_until=bootstrap_until,
    )


def listed_in(*fs: Features) -> dict[str, list[int]]:
    results, _ = classify(list(fs), P, ANCHOR)
    return {c: [m.game_id for m in results[c].members] for c in CATEGORIES}


# ----------------------------------------------------------------------------- shapes


def test_a_flat_game_shows_no_growth_despite_its_rhythm() -> None:
    f = features(hourly(lambda d: 800.0))
    assert f.basis == "hour" and f.matched_pairs == 72 and f.confidence == "high"
    assert f.growth == pytest.approx(0, abs=1e-9)
    assert f.slope14 == pytest.approx(0, abs=0.005)
    assert f.spike is False and f.held_days == 0 and f.labels == ()
    assert all(not ids for ids in listed_in(f).values())


def test_a_recent_jump_is_a_breakout_but_flagged_unconfirmed() -> None:
    f = features(hourly(lambda d: 3000.0 if d >= -4 else 1000.0))
    assert f.growth == pytest.approx(math.log(3100 / 1100), abs=0.01)
    assert f.acceleration is not None and f.acceleration > 0
    assert f.spike is False and f.held_days == 4
    assert "unconfirmed" in f.labels  # four days in, it could still turn out to be a spike
    lists = listed_in(f)
    assert lists["rapid_breakout"] == [1]
    results, _ = classify([f], P, ANCHOR)
    texts = " ".join(line["text"] for line in results["rapid_breakout"].members[0].explanation)
    assert "72 of 72 hours matched" in texts and "cannot be told from a spike" in texts
    last = results["rapid_breakout"].members[0].explanation[-1]
    assert last["evidence"] == "hypothesis" and "not a forecast" in last["text"]
    levels = {line["evidence"] for line in results["rapid_breakout"].members[0].explanation}
    assert levels <= {"observed", "derived", "inferred", "hypothesis"}


def test_a_small_game_doubling_is_not_a_breakout() -> None:
    f = features(hourly(lambda d: 120.0 if d >= -4 else 60.0))
    assert f.growth is not None and f.growth < math.log(2)  # damping: 60 -> 120 is not "x2"
    assert listed_in(f)["rapid_breakout"] == []


def test_a_burst_that_ended_is_a_spike_and_joins_no_growth_list() -> None:
    f = features(hourly(lambda d: 5000.0 if -9 <= d < -7 else 1000.0))
    assert f.spike is True and "spike" in f.labels
    assert f.spike_day in (ANCHOR - 9 * DAY, ANCHOR - 8 * DAY)
    lists = listed_in(f)
    assert lists["rapid_breakout"] == [] and lists["sustained_growth"] == []


def test_a_seven_day_step_is_not_mistaken_for_a_spike() -> None:
    # A lasting jump is "elevated" for exactly seven days (until the week-earlier day is high too).
    f = features(hourly(lambda d: 3000.0 if d >= -12 else 1000.0))
    assert f.spike is False


def test_steady_growth_is_sustained_and_steady_loss_is_declining() -> None:
    up = features(hourly(lambda d: 500.0 * math.exp(0.05 * (d + 40))), game_id=1)
    down = features(hourly(lambda d: 4000.0 * math.exp(-0.05 * (d + 40))), game_id=2)
    assert up.slope14 == pytest.approx(0.05, abs=0.01)
    assert up.up_share is not None and up.up_share >= P.up_day_share
    assert down.slope14 is not None and down.slope14 < -P.slope_threshold
    lists = listed_in(up, down)
    assert lists["sustained_growth"] == [1] and lists["declining"] == [2]
    assert lists["rapid_breakout"] == []  # +5 % a day is not a doubling in a week
    assert up.momentum is not None and down.momentum is not None and up.momentum > down.momentum


def test_a_large_level_game_is_established() -> None:
    f = features(hourly(lambda d: 5000.0))
    assert f.slope28 == pytest.approx(0, abs=P.established_max_abs_slope)
    assert listed_in(f)["established"] == [1]
    assert listed_in(features(hourly(lambda d: 500.0)))["established"] == []


# ----------------------------------------------------------------------------- data sufficiency


def test_too_little_history_means_no_growth_and_no_category() -> None:
    f = features(hourly(lambda d: 900.0 * math.exp(0.1 * d), days=6))
    assert f.valid_days == 6 and f.growth is None and f.slope14 is None
    assert f.spike is None and f.confidence == "low"
    lists = listed_in(f)
    assert all(not ids for c, ids in lists.items() if c != "early_signal")


def test_too_few_matched_hours_means_no_growth_figure() -> None:
    hours = hourly(lambda d: 2000.0 if d >= -4 else 1000.0)
    for t in range(ANCHOR - 3 * DAY, ANCHOR - 3 * DAY + 24 * HOUR):  # lose a whole recent day
        hours.pop(t, None)
    f = features(hours)
    assert f.matched_pairs == 48 and f.matched_share == pytest.approx(48 / 72)
    assert f.recent_mean is not None  # the means are still reported...
    assert f.growth is None  # ...but 67 % matched is under the 75 % floor


def test_daily_only_games_are_flagged_and_never_get_an_early_signal() -> None:
    days = {ANCHOR - i * DAY: 400.0 * math.exp(-0.04 * i) for i in range(1, 41)}
    f = features(vendor_days=days, created=NOW - 10 * DAY)
    assert f.basis == "day" and f.matched_possible == 3
    assert "lower_resolution" in f.labels and f.confidence == "low"
    assert f.growth is not None and f.growth > 0
    assert f.early_signal is None
    lists = listed_in(f)
    assert lists["early_signal"] == [] and lists["sustained_growth"] == [1]


def test_hourly_data_wins_when_a_game_has_both() -> None:
    hours = hourly(lambda d: 1000.0)
    days = {ANCHOR - i * DAY: 9999.0 for i in range(1, 41)}
    assert features(hours, vendor_days=days).basis == "hour"
    # A game that dropped back to daily tracking a while ago is scored on its daily points.
    stale_hours = {t: v for t, v in hours.items() if t < ANCHOR - 20 * DAY}
    assert features(stale_hours, vendor_days=days).basis == "day"


# ----------------------------------------------------------------------------- labels


def test_growth_right_after_an_update_is_an_update_bump() -> None:
    hours = hourly(lambda d: 1800.0 if d >= -3 else 1000.0)
    bump = features(hours, updates=(ANCHOR - 3 * DAY - 10 * HOUR,))
    assert bump.update_bump and "update_bump" in bump.labels
    assert bump.momentum is not None
    plain = features(hours)
    assert not plain.update_bump
    assert plain.momentum is not None and bump.momentum < plain.momentum  # penalised
    # An update three weeks ago has nothing to do with this week's rise.
    assert not features(hours, updates=(ANCHOR - 21 * DAY,)).update_bump
    # Once the rise has held five days it is no longer called a bump.
    held = features(hourly(lambda d: 1800.0 if d >= -6 else 1000.0), updates=(ANCHOR - 6 * DAY,))
    assert held.held_days >= P.hold_days and not held.update_bump


def test_find_spike_needs_enough_history() -> None:
    assert find_spike({START + i * DAY: 0.0 for i in range(9)}, ANCHOR, P) == (None, None, None)


# ----------------------------------------------------------------------------- early signals


def _launch(days: float = 3.0) -> dict[int, float]:
    start = NOW - int(days * DAY)
    return {t: 80.0 * math.exp(0.3 * (t - start) / DAY) for t in range(start, NOW, HOUR)}


def test_a_new_rising_game_is_an_early_signal() -> None:
    f = features(_launch(), created=NOW - 20 * DAY)
    assert f.is_new and "new" in f.labels
    assert f.early_signal == pytest.approx(
        math.log((f.early_recent + 100) / (f.early_previous + 100))
    )  # type: ignore[operator]
    assert f.early_signal is not None and f.early_signal > 0 and f.early_pairs == 24
    assert f.growth is None  # three days of data: nothing else can be computed
    lists = listed_in(f)
    assert lists["early_signal"] == [1]
    assert all(not ids for c, ids in lists.items() if c != "early_signal")


def test_early_signal_rules() -> None:
    old = features(_launch(), created=NOW - 400 * DAY)
    assert not old.is_new and listed_in(old)["early_signal"] == []
    # "Discovered recently" counts only after the database's first week: before that every
    # game is new to an empty database.
    recent = NOW - 2 * DAY
    assert not features(_launch(), discovered=recent, bootstrap_until=NOW).is_new
    assert features(_launch(), discovered=recent, bootstrap_until=NOW - 30 * DAY).is_new
    # Stale data is not "the last 24 hours".
    stale = features(_launch(), created=NOW - 20 * DAY, now=NOW + 3 * DAY)
    assert stale.early_signal is None
    # Too small to matter.
    tiny = {t: v / 20 for t, v in _launch().items()}
    assert listed_in(features(tiny, created=NOW - 20 * DAY))["early_signal"] == []


# ----------------------------------------------------------------------------- resurgence


def test_resurgence_needs_an_old_game_and_an_old_peak() -> None:
    hours = hourly(lambda d: 800.0 * math.exp(0.08 * max(0.0, d + 10)))
    created = NOW - 3 * 365 * DAY

    def with_peak(on: int, peak: int = 20_000) -> Features:
        return features(
            hours, created=created, stats=StatInputs(all_time_peak=peak, all_time_peak_on=on)
        )

    comeback = with_peak(ANCHOR - 200 * DAY)
    assert comeback.held_days >= P.hold_days
    assert listed_in(comeback)["resurgence"] == [1]
    # A peak set this week is a breakout, not a comeback.
    assert listed_in(with_peak(ANCHOR - 5 * DAY))["resurgence"] == []
    # Not far enough below the peak.
    assert listed_in(with_peak(ANCHOR - 200 * DAY, peak=1200))["resurgence"] == []
    # A young game cannot "come back".
    young = features(
        hours,
        created=NOW - 100 * DAY,
        stats=StatInputs(all_time_peak=20_000, all_time_peak_on=ANCHOR - 200 * DAY),
    )
    assert listed_in(young)["resurgence"] == []


# ----------------------------------------------------------------------------- small, high potential


def _small(game_id: int, quality: float, *, growing: bool = True) -> Features:
    level = 100.0 + 15 * game_id
    stats = StatInputs(
        visits=1_000_000,
        visits_at=NOW,
        visits_earlier=1_000_000 - int(40_000 / quality),
        visits_earlier_at=NOW - 2 * DAY,
        favourites=int(2000 * quality),
        likes_percent=60 + 30 * quality,
    )
    rate = 0.02 if growing else -0.02
    return features(hourly(lambda d: level * math.exp(rate * d)), game_id=game_id, stats=stats)


def test_small_high_potential_takes_the_top_quartile_of_growing_small_games() -> None:
    cohort = [_small(i, quality=i / 10) for i in range(1, 11)]
    assert cohort[0].session_minutes is not None and cohort[0].favourites_per_1k_visits == 0.2
    results, engagement = classify(cohort, P, ANCHOR)
    result = results["small_high_potential"]
    assert result.eligible == 10 and len(engagement) == 10
    assert [m.game_id for m in result.members] == [10, 9, 8]  # the best 3 of 10, in order
    texts = " ".join(line["text"] for line in result.members[0].explanation)
    assert "minutes per visit" in texts and "Engagement score" in texts
    assert any(line["evidence"] == "inferred" for line in result.members[0].explanation)

    # A shrinking game is not listed however engaging it looks.
    shrinking = [*cohort[:9], _small(10, quality=1.0, growing=False)]
    members = classify(shrinking, P, ANCHOR)[0]["small_high_potential"].members
    assert 10 not in [m.game_id for m in members]

    # With too few small games there is no quartile to take.
    assert classify(cohort[:5], P, ANCHOR)[0]["small_high_potential"].members == []


def test_components_are_json_ready() -> None:
    import json

    f = features(hourly(lambda d: 800.0))
    stored = json.loads(json.dumps(f.components()))
    assert stored["basis"] == "hour" and stored["labels"] == [] and stored["growth"] is not None
