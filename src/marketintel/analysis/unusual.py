"""Player counts that look unusual: possibly bots, possibly idle players.

How it works
------------
A provider's player count is the number of connected clients. It says nothing about whether a
person is behind each one. Some games run automated accounts to look popular, and taken at
face value such a game would make its whole tag look in demand. This module looks for five
signs in the data already stored (``docs/methodology.md`` section 16):

* **flat day**: real players sleep, so a real count rises and falls over the day. For each
  recent *full* day the quietest hour is divided by the busiest (leaving out the single most
  extreme hour at each end, so one odd reading decides nothing), and the typical (median) day
  is taken. A ratio near 1 means the count barely moved.
* **long sessions**: players x 1440 / visits a day is the average length of a visit in minutes
  (methodology 7.8). Many connected players with few new visits means each "player" stays for
  hours.
* **few favourites** and **few votes**: favourites, or likes plus dislikes, per visit far below
  the typical tracked game. Bots do not favourite or vote. Each alone is only *supporting*
  evidence: an unloved game shows it too.

A game gets the label ``unusual_count`` on either of the first two signs, or on the last two
together.

What this cannot do
-------------------
None of the signs proves botting. A game where real people leave an idle character running
overnight shows the same flat curve and the same long sessions. So the label says the count *looks unusual*, never that a game
is botted, and it is a **hypothesis** like every other score. The owner's own mark
(``gameplay/trust.py``) overrules it in both directions. Bots that rejoin over and over inflate
visits as well as players and show none of these signs.

Games under ``unusual_min_players`` are not checked: they are too small to distort a total, and
a count of two or three players is flat by accident.
"""

from __future__ import annotations

import dataclasses
import statistics
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from marketintel.analysis.features import Features
from marketintel.analysis.params import MethodParams
from marketintel.timeutil import DAY

LABEL = "unusual_count"
FLAT_DAY = "flat_day"
LONG_SESSIONS = "long_sessions"
FEW_FAVOURITES = "few_favourites"
FEW_VOTES = "few_votes"
#: Any one of these raises the label.
PRIMARY_SIGNS = (FLAT_DAY, LONG_SESSIONS)
#: These raise it only together.
SUPPORTING_SIGNS = (FEW_FAVOURITES, FEW_VOTES)


def day_swing(
    hours: Mapping[int, float], anchor: int, params: MethodParams
) -> tuple[float | None, int]:
    """(quietest hour / busiest hour on the typical full day, full days used).

    The ratio is ``None`` until ``flat_min_days`` full days exist in the window before
    ``anchor``. A full day has ``flat_full_day_hours`` of its 24 hourly buckets: with fewer, the
    missing hours could be exactly the quiet ones and the day would look flatter than it was.
    """
    by_day: dict[int, list[float]] = {}
    start = anchor - params.flat_window_days * DAY
    for t, players in hours.items():
        if start <= t < anchor:
            by_day.setdefault(t - t % DAY, []).append(players)
    ratios = []
    for values in by_day.values():
        if len(values) < params.flat_full_day_hours:
            continue
        ordered = sorted(values)
        low, high = ordered[1], ordered[-2]  # second-quietest and second-busiest hour
        if high > 0:
            ratios.append(low / high)
    if len(ratios) < params.flat_min_days:
        return None, len(ratios)
    return statistics.median(ratios), len(ratios)


# --------------------------------------------------------------------------- the assessment


def size_of(f: Features) -> float | None:
    """The game's recent size in players: the recent window, or its newest valid day."""
    return f.recent_mean if f.recent_mean is not None else f.last_day_mean


def _typical(
    features: Sequence[Features],
    value: Callable[[Features], float | None],
    params: MethodParams,
) -> float | None:
    """Median of a per-visit ratio among games big enough to compare, if there are enough."""
    cohort = [
        v
        for f in features
        if (v := value(f)) is not None
        and (f.visits or 0) >= params.few_favourites_min_visits
        and (size_of(f) or 0.0) >= params.unusual_min_players
    ]
    if len(cohort) < params.few_favourites_min_cohort:
        return None
    return statistics.median(cohort)


def _favourites(f: Features) -> float | None:
    return f.favourites_per_1k_visits


def _votes(f: Features) -> float | None:
    return f.votes_per_1k_visits


def typical_favourites(features: Sequence[Features], params: MethodParams) -> float | None:
    """Median favourites per 1,000 visits among comparable games."""
    return _typical(features, _favourites, params)


def typical_votes(features: Sequence[Features], params: MethodParams) -> float | None:
    """Median likes plus dislikes per 1,000 visits among comparable games."""
    return _typical(features, _votes, params)


def assess(
    features: Sequence[Features],
    hours: Mapping[int, Mapping[int, float]],
    *,
    anchor: int,
    params: MethodParams,
) -> list[Features]:
    """The same features with the count signs filled in and the label added where it applies.

    ``hours`` maps a game id to its hourly buckets (the same data the features were built from).
    """
    usual_favourites = typical_favourites(features, params)
    usual_votes = typical_votes(features, params)
    out: list[Features] = []
    for f in features:
        ratio, days = day_swing(hours.get(f.game_id, {}), anchor, params)
        signs: list[str] = []
        size = size_of(f)
        enough_visits = (f.visits or 0) >= params.few_favourites_min_visits
        if size is not None and size >= params.unusual_min_players:
            if ratio is not None and ratio >= params.flat_min_ratio:
                signs.append(FLAT_DAY)
            if f.session_minutes is not None and f.session_minutes >= params.long_session_minutes:
                signs.append(LONG_SESSIONS)
            if (
                usual_favourites is not None
                and f.favourites_per_1k_visits is not None
                and enough_visits
                and f.favourites_per_1k_visits < params.few_favourites_ratio * usual_favourites
            ):
                signs.append(FEW_FAVOURITES)
            if (
                usual_votes is not None
                and f.votes_per_1k_visits is not None
                and enough_visits
                and f.votes_per_1k_visits < params.few_votes_ratio * usual_votes
            ):
                signs.append(FEW_VOTES)
        flagged = any(s in PRIMARY_SIGNS for s in signs) or all(
            s in signs for s in SUPPORTING_SIGNS
        )
        labels = f.labels
        if flagged and LABEL not in labels:
            labels = (*labels, LABEL)
        out.append(
            dataclasses.replace(
                f,
                swing_ratio=ratio,
                swing_days=days,
                count_signs=tuple(signs),
                labels=labels,
            )
        )
    return out


def is_flagged(f: Features) -> bool:
    return LABEL in f.labels


def reasons_from(components: Mapping[str, Any]) -> list[str]:
    """One plain sentence per sign, with the numbers behind it.

    ``components`` is a score's stored components (or a :class:`Features` as a dict), so the
    same wording serves the scoring run, the API and the command line.
    """
    c = components
    signs = [str(s) for s in c.get("count_signs") or []]
    lines: list[str] = []
    if FLAT_DAY in signs and c.get("swing_ratio") is not None:
        lines.append(
            f"On a typical day its quietest hour still holds {c['swing_ratio']:.0%} of its "
            f"busiest (over {int(c.get('swing_days') or 0)} full days). A count made of real "
            "players usually rises and falls far more over a day."
        )
    if LONG_SESSIONS in signs and c.get("session_minutes") is not None:
        lines.append(
            f"Its players and visits imply about {c['session_minutes'] / 60:.1f} hours per "
            "visit: many connected players, few new visits."
        )
    if FEW_FAVOURITES in signs and c.get("favourites_per_1k_visits") is not None:
        lines.append(
            f"It has {c['favourites_per_1k_visits']:.2f} favourites per 1,000 visits, under a "
            "tenth of the typical tracked game. Weak on its own: an unloved game shows this too."
        )
    if FEW_VOTES in signs and c.get("votes_per_1k_visits") is not None:
        lines.append(
            f"It has {c['votes_per_1k_visits']:.3f} likes and dislikes per 1,000 visits, under a "
            "tenth of the typical tracked game. Weak on its own, like few favourites."
        )
    return lines


def reasons_for(f: Features) -> list[str]:
    return reasons_from(f.components())
