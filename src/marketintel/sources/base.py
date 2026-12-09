"""The provider-neutral data model and the ``DataSource`` interface.

How it works
------------
Every provider (CCUCheck, the synthetic demo vendor, maybe BloxScout later) is
wrapped by an
*adapter*. The adapter turns that provider's JSON into these small, frozen dataclasses. Everything
downstream (the collector, the database code, later the analytics) only sees these types, so:

* swapping or adding a provider means writing one adapter, not touching the core;
* a provider's quirks (place ids vs universe ids, field names, date formats) stay in its adapter.

Missing values are ``None``, never 0. A provider that doesn't report likes gives ``likes=None``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

Resolution = Literal["10min", "hour", "day"]
# A provider with two genre levels ("Simulation" and, below it, "Tycoon") is stored as
# one label, "Simulation > Tycoon". The vocabulary matches either part (gameplay/taxonomy.py).
GENRE_SEPARATOR = " > "
Period = Literal["day", "week"]
Direction = Literal["rising", "falling"]


def likes_percent(up: int | None, down: int | None) -> float | None:
    """Share of votes that are likes, 0 to 100. Unknown (not 0) when nobody has voted."""
    if up is None or down is None or up + down <= 0:
        return None
    return round(100.0 * up / (up + down), 1)


class SourceError(Exception):
    """Base class for provider failures."""


class NotFoundError(SourceError):
    """404: unknown game, or one the provider hides (CCUCheck hides games found < 14 days ago)."""


class UnauthorizedError(SourceError):
    """401/403: bad or missing key. Fatal for the run; retrying won't help."""


class RateLimitedError(SourceError):
    """429 that we should not wait out (e.g. the daily quota is spent)."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class BudgetExhaustedError(SourceError):
    """Our own daily budget guard refused the request (see http/budget.py)."""


class TransientError(SourceError):
    """5xx, timeouts or connection errors that persisted after all retries."""


class BadResponseError(SourceError):
    """The provider answered, but not with the JSON shape we expect."""


@dataclass(frozen=True)
class GameRef:
    """How a provider identifies a game. At least one id is set."""

    place_id: int | None = None
    universe_id: int | None = None
    name: str | None = None

    def __post_init__(self) -> None:
        if self.place_id is None and self.universe_id is None:
            raise ValueError("GameRef needs a place_id or a universe_id")

    @property
    def lookup_id(self) -> int:
        """The id to put in a provider URL (place id preferred; CCUCheck accepts both)."""
        return self.place_id if self.place_id is not None else int(self.universe_id or 0)


@dataclass(frozen=True)
class ListEntry:
    """One row of a list: a chart, top, rising or search result."""

    position: int
    game: GameRef | None  # None when the provider hides the game (e.g. hidden: recent)
    players: int | None = None
    visits: int | None = None
    favourites: int | None = None
    likes_percent: float | None = None
    category: str | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ListSnapshot:
    list_kind: str  # e.g. "chart:up-and-coming", "rising:day:rising", "top", "search:dino"
    as_of: int | None
    entries: tuple[ListEntry, ...]


@dataclass(frozen=True)
class GameDetails:
    ref: GameRef
    as_of: int | None
    name: str | None = None
    category: str | None = None
    creator_name: str | None = None
    creator_type: str | None = None
    players_now: int | None = None
    visits: int | None = None
    favourites: int | None = None
    likes: int | None = None
    dislikes: int | None = None
    likes_percent: float | None = None
    all_time_peak: int | None = None
    all_time_peak_on: int | None = None
    created_on_roblox: int | None = None
    updated_on_roblox: int | None = None
    tracked_since: int | None = None


@dataclass(frozen=True)
class SeriesPoint:
    bucket_start: int
    players_avg: float | None
    players_peak: int | None = None
    players_low: int | None = None


@dataclass(frozen=True)
class Series:
    ref: GameRef
    resolution: Resolution
    as_of: int | None
    range_from: int | None  # the period the provider says this response covers
    range_to: int | None
    points: tuple[SeriesPoint, ...]
    vendor_gaps: int | None = None  # buckets the provider itself is missing


@dataclass(frozen=True)
class ChangeEvent:
    ref: GameRef
    kind: str
    observed_at: int
    detail: str | None = None


class DataSource(Protocol):
    """What every provider adapter must offer. Unsupported calls raise ``NotImplementedError``."""

    name: str

    def charts(self, *, limit: int, run_id: int | None = None) -> list[ListSnapshot]: ...

    def top(self, *, offset: int, limit: int, run_id: int | None = None) -> ListSnapshot: ...

    def rising(
        self,
        *,
        period: Period,
        direction: Direction,
        min_players: int,
        limit: int,
        run_id: int | None = None,
    ) -> ListSnapshot: ...

    def search(self, *, query: str, limit: int, run_id: int | None = None) -> ListSnapshot: ...

    def game(self, ref: GameRef, *, run_id: int | None = None) -> GameDetails: ...

    def history(
        self, ref: GameRef, *, days: int, resolution: Resolution, run_id: int | None = None
    ) -> Series: ...

    def compare(
        self, refs: list[GameRef], *, days: int, run_id: int | None = None
    ) -> list[Series]: ...

    def changes(self, ref: GameRef, *, run_id: int | None = None) -> list[ChangeEvent]: ...
