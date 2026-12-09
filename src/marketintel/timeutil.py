"""Time handling: everything is UTC, stored as integer Unix seconds.

How it works
------------
* The database stores every timestamp as an ``INTEGER`` number of seconds since 1970-01-01 UTC.
  Integers sort, compare and index faster than text, and they can't carry a wrong time zone
  (see docs/adr/0006-utc-epoch-time.md).
* Code never calls ``datetime.now()`` directly. It asks a :class:`Clock`. Production uses
  :class:`SystemClock`; tests and the synthetic demo use :class:`SimClock`, whose time only moves
  when told to. That makes "what happens after a 5-day outage?" a one-line test instead of a
  5-day wait.
"""

from __future__ import annotations

import time
from datetime import UTC, date, datetime
from typing import Protocol

DAY = 86_400
HOUR = 3_600
MINUTE = 60


class Clock(Protocol):
    """Source of the current time and of waiting."""

    def now(self) -> int:
        """Current time as Unix seconds (UTC)."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait. A simulated clock just advances instead of blocking."""
        ...


class SystemClock:
    """The real wall clock."""

    def now(self) -> int:
        return int(time.time())

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class SimClock:
    """A controllable clock for tests and simulations. ``sleep`` advances time instantly."""

    def __init__(self, start: int) -> None:
        self._now = float(start)
        self.slept: float = 0.0  # total simulated sleeping, handy for assertions

    def now(self) -> int:
        return int(self._now)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._now += seconds
            self.slept += seconds

    def advance(self, seconds: float) -> None:
        self._now += seconds

    def set(self, epoch: int) -> None:
        self._now = float(epoch)


def utc_day(epoch: int) -> str:
    """The UTC calendar day of a timestamp, e.g. ``'2026-12-03'``. Provider quotas reset per UTC day."""
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%d")


def day_start(epoch: int) -> int:
    """Midnight UTC at the start of the day containing ``epoch``."""
    return epoch - (epoch % DAY)


def parse_iso(value: str | None) -> int | None:
    """Parse an ISO-8601 timestamp or date (``2026-12-03``, ``...T10:00:00Z``, with offsets) to Unix seconds.

    Returns ``None`` for missing or unparseable values: a bad timestamp from a provider becomes
    *unknown*, never a made-up value.
    """
    if not value:
        return None
    text = value.strip()
    try:
        if len(text) == 10:  # a plain date
            d = date.fromisoformat(text)
            return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:  # treat naive values as UTC rather than local time
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def to_iso(epoch: int | None) -> str:
    """Format Unix seconds as ``2026-12-03T10:00:00Z`` (or ``'-'`` for unknown)."""
    if epoch is None:
        return "-"
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
