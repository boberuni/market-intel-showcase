"""Player counts that look unusual (bots or idle players), on hand-made series.

The series come from the same helpers as the trend tests, so a "real" game here has the usual
day and weekend rhythm and a "botted" one is the same game with the rhythm removed.
"""

from __future__ import annotations

import dataclasses

import pytest

from marketintel.analysis.categories import classify
from marketintel.analysis.features import Features, StatInputs
from marketintel.analysis.tags import tag_demand
from marketintel.analysis.unusual import (
    FEW_FAVOURITES,
    FEW_VOTES,
    FLAT_DAY,
    LABEL,
    LONG_SESSIONS,
    assess,
    day_swing,
    reasons_for,
)
from marketintel.gameplay import trust
from marketintel.timeutil import DAY, HOUR

from .test_trend_features import ANCHOR, NOW, P, features, hourly


def flat(players: float, *, days: int = 40) -> dict[int, float]:
    """A count with no day or weekend rhythm at all, bar a ripple of 1 %."""
    return {
        t: players * (1.0 + 0.01 * ((t // HOUR) % 3 - 1))
        for t in range(ANCHOR - days * DAY, ANCHOR, HOUR)
    }


def judged(hours: dict[int, float], **kwargs: object) -> Features:
    f = features(hours, **kwargs)  # type: ignore[arg-type]
    return assess([f], {f.game_id: hours}, anchor=ANCHOR, params=P)[0]


def visits(per_day: int, favourites: int = 50_000) -> StatInputs:
    """Counters whose visit total grew by ``per_day`` over the last day."""
    return StatInputs(
        visits=10_000_000,
        visits_at=NOW,
        visits_earlier=10_000_000 - per_day,
        visits_earlier_at=NOW - DAY,
        favourites=favourites,
    )


# ----------------------------------------------------------------------------- flat day


def test_a_count_with_a_daily_rhythm_is_not_flagged() -> None:
    f = judged(hourly(lambda d: 50_000.0))
    assert (
        f.swing_ratio is not None and 0.4 < f.swing_ratio < 0.6
    )  # the quiet hour is half the peak
    assert f.swing_days == P.flat_window_days
    assert f.count_signs == () and LABEL not in f.labels


def test_a_count_that_never_moves_is_flagged_as_flat() -> None:
    f = judged(flat(500_000.0))
    assert f.swing_ratio is not None and f.swing_ratio > 0.95
    assert f.count_signs == (FLAT_DAY,)
    assert LABEL in f.labels
    (reason,) = reasons_for(f)
    assert "quietest hour" in reason and "7 full days" in reason


def test_flatness_waits_for_three_full_days() -> None:
    f = judged(flat(500_000.0, days=2))
    assert (f.swing_ratio, f.swing_days) == (None, 2)
    assert LABEL not in f.labels  # two days are not enough to say anything


def test_a_day_missing_its_quiet_hours_is_not_judged() -> None:
    # 18 of 24 hours make a valid day for growth, but the six missing ones could be the night.
    hours = {t: v for t, v in hourly(lambda d: 50_000.0).items() if (t % DAY) // HOUR >= 6}
    ratio, days = day_swing(hours, ANCHOR, P)
    assert (ratio, days) == (None, 0)


def test_one_odd_hour_a_day_does_not_hide_a_flat_count() -> None:
    hours = flat(500_000.0)
    for t in hours:
        if (t % DAY) // HOUR == 4:
            hours[t] = 0.0  # e.g. a restart: the whole farm drops for one hour, every day
    f = judged(hours)
    assert FLAT_DAY in f.count_signs


def test_small_games_are_not_checked() -> None:
    f = judged(flat(40.0))
    assert f.swing_ratio is not None and f.swing_ratio > 0.95  # the number is still recorded
    assert f.count_signs == () and LABEL not in f.labels


# ----------------------------------------------------------------------------- sessions, favourites


def test_many_players_with_few_visits_means_long_sessions() -> None:
    # 50,000 players all day with 100,000 visits a day: each visit lasts 12 hours.
    f = judged(hourly(lambda d: 50_000.0), stats=visits(per_day=100_000))
    assert f.session_minutes is not None and f.session_minutes > 600
    assert f.count_signs == (LONG_SESSIONS,) and LABEL in f.labels
    assert "hours per visit" in reasons_for(f)[0]

    normal = judged(hourly(lambda d: 50_000.0), stats=visits(per_day=5_000_000))
    assert normal.session_minutes is not None and normal.session_minutes < 30
    assert normal.count_signs == ()


def test_few_favourites_is_recorded_but_does_not_flag_alone() -> None:
    hours = hourly(lambda d: 5_000.0)
    cohort = [features(hours, game_id=i, stats=visits(4_000_000)) for i in range(1, 26)]
    unloved = features(hours, game_id=99, stats=visits(4_000_000, favourites=200))
    out = assess(
        [*cohort, unloved], {f.game_id: hours for f in [*cohort, unloved]}, anchor=ANCHOR, params=P
    )
    by_id = {f.game_id: f for f in out}
    assert by_id[99].count_signs == (FEW_FAVOURITES,)
    assert LABEL not in by_id[99].labels  # weak evidence on its own
    assert all(by_id[i].count_signs == () for i in range(1, 26))

    # With too few games to compare with, "typical" is not computed and nothing is said.
    alone = assess([unloved], {99: hours}, anchor=ANCHOR, params=P)[0]
    assert alone.count_signs == ()


# ----------------------------------------------------------------------------- what follows from a flag


def test_a_listed_game_with_an_unusual_count_says_so_in_its_explanation() -> None:
    f = judged(flat(500_000.0))
    results, _ = classify([f], P, ANCHOR)
    (member,) = results["established"].members
    texts = [line["text"] for line in member.explanation]
    caveat = next(t for t in texts if "looks unusual" in t)
    assert "cannot tell bots from real players who idle" in caveat


def test_the_owners_mark_decides_which_games_are_set_aside() -> None:
    owner = {
        2: trust.CountMark(2, "trust", "people really do idle here", NOW),
        3: trust.CountMark(3, "distrust", "", NOW),
    }
    # 1 and 2 are flagged by the method; 3 is not, but the owner distrusts it.
    assert trust.set_aside([1, 2], owner) == {1, 3}
    assert trust.shown_labels(["new", LABEL], "trust") == ["new"]
    assert trust.shown_labels(["new", LABEL], None) == ["new", LABEL]
    assert trust.shown_labels(["new"], "distrust") == ["new", "count_distrusted"]


def test_tag_demand_is_stored_with_and_without_the_set_aside_games() -> None:
    real = [judged(hourly(lambda d: 1_000.0), game_id=i) for i in range(1, 6)]
    farm = judged(flat(500_000.0), game_id=6)
    tags = {f.game_id: {"theme_anime"} for f in [*real, farm]}
    params = dataclasses.replace(P, tag_min_games=5)

    (plain,) = tag_demand([*real, farm], tags, now=NOW, params=params)
    assert plain.set_aside_games == 0 and plain.players_trusted == plain.players

    (row,) = tag_demand([*real, farm], tags, now=NOW, params=params, set_aside={6})
    assert row.games == 6 and row.set_aside_games == 1
    assert row.players is not None and row.players > 500_000  # everything, as before
    assert row.players_trusted is not None and 4_000 < row.players_trusted < 7_000
    assert row.growth is not None and row.growth_trusted is not None


# ----------------------------------------------------------------------------- votes


def test_few_votes_and_few_favourites_together_raise_the_flag() -> None:
    hours = hourly(lambda d: 5_000.0)

    def game(game_id: int, favourites: int, votes: int) -> Features:
        stats = dataclasses.replace(visits(4_000_000, favourites=favourites), votes=votes)
        return features(hours, game_id=game_id, stats=stats)

    cohort = [game(i, 50_000, 9_000) for i in range(1, 26)]
    silent = game(97, 200, 40)  # neither favourited nor voted on
    unvoted = game(98, 50_000, 40)  # favourited like the others, hardly voted on
    everyone = [*cohort, silent, unvoted]
    out = {
        f.game_id: f
        for f in assess(everyone, {f.game_id: hours for f in everyone}, anchor=ANCHOR, params=P)
    }
    assert out[97].count_signs == (FEW_FAVOURITES, FEW_VOTES) and LABEL in out[97].labels
    assert out[98].count_signs == (FEW_VOTES,) and LABEL not in out[98].labels
    assert out[98].votes_per_1k_visits == pytest.approx(0.004)
    assert any("likes and dislikes per 1,000 visits" in line for line in reasons_for(out[97]))
