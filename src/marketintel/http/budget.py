"""The daily request budget: atomic, crash-safe reservations stored in SQLite.

How it works
------------
Providers give a fixed number of requests per UTC day (CCUCheck: 1,000 per account). Going over
gets us refused, so we keep our own, lower **ceiling** (800) and account for every request:

1. **Reserve.** Before a request is sent, :meth:`BudgetGuard.reserve` opens a ``BEGIN IMMEDIATE``
   transaction, counts today's reserved and used rows, and inserts a ``reserved`` row only if
   there's room. ``BEGIN IMMEDIATE`` holds SQLite's write lock, so two processes can't both see
   "1 left" and both take it. The row is **committed before the request goes out**.
2. **Settle.** After the attempt, the row becomes ``used``, since we assume failed calls count
   too. If we decided not to send at all, it becomes ``released``.
3. **Crash safety.** If the process dies between 1 and 2, the row stays ``reserved``, and
   ``reserved`` rows count as spent. We can therefore over-count after a crash, but never
   under-count. :meth:`sweep_orphans` later turns expired reservations into ``used``.
4. **Priorities.** A job of priority *p* may only reserve while usage < ceiling * fraction[p]
   (for example, search stops at 60 % of the ceiling). Cheap, low-value work stops first and the
   history fetches that prevent gaps keep their headroom.
5. **Reconciliation.** Providers report ``RateLimit-Remaining``. :meth:`observe` stores it, and
   the guard uses whichever is higher: our own count, or the provider's implied usage
   (``limit - remaining``). If another tool used the same account, we notice.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass

from marketintel.config import PRIORITY_NAMES, ProviderSettings
from marketintel.db.connection import transaction
from marketintel.sources.base import BudgetExhaustedError
from marketintel.timeutil import Clock, utc_day

RESERVATION_LEASE_SECONDS = 300


@dataclass(frozen=True)
class BudgetUsage:
    source: str
    day: str
    used: int
    reserved: int
    released: int
    provider_used: int | None  # implied by the last RateLimit-Remaining header today
    ceiling: int
    daily_limit: int

    @property
    def effective_used(self) -> int:
        ours = self.used + self.reserved
        return max(ours, self.provider_used) if self.provider_used is not None else ours

    @property
    def drift(self) -> int | None:
        """Provider-implied usage minus our own count (positive = something else used the key)."""
        if self.provider_used is None:
            return None
        return self.provider_used - (self.used + self.reserved)


class BudgetGuard:
    def __init__(
        self,
        conn: sqlite3.Connection,
        provider: ProviderSettings,
        fractions: dict[str, float],
        clock: Clock,
    ) -> None:
        self._conn = conn
        self._p = provider
        self._fractions = fractions
        self._clock = clock

    def _check_independent(self) -> None:
        # A reservation must commit on its own. Inside someone else's transaction it would be
        # rolled back together with their data, and the request would be "forgotten".
        if self._conn.in_transaction:
            raise RuntimeError("budget reservations must not run inside another transaction")

    def limit_for(self, priority: str) -> int:
        if priority not in PRIORITY_NAMES:
            raise ValueError(f"unknown priority {priority!r}")
        return math.floor(self._p.ceiling * self._fractions.get(priority, 1.0))

    def usage(self, day: str | None = None) -> BudgetUsage:
        day = day or utc_day(self._clock.now())
        counts = {"used": 0, "reserved": 0, "released": 0}
        for state, n in self._conn.execute(
            "SELECT state, COUNT(*) FROM budget_reservations WHERE source = ? AND utc_day = ?"
            " GROUP BY state",
            (self._p.name, day),
        ):
            counts[str(state)] = int(n)
        obs = self._conn.execute(
            "SELECT quota_limit, remaining FROM budget_observations WHERE source = ? AND utc_day = ?"
            " ORDER BY observed_at DESC, id DESC LIMIT 1",
            (self._p.name, day),
        ).fetchone()
        provider_used = None
        if obs is not None and obs[0] is not None and obs[1] is not None:
            provider_used = max(0, int(obs[0]) - int(obs[1]))
        return BudgetUsage(
            source=self._p.name,
            day=day,
            used=counts["used"],
            reserved=counts["reserved"],
            released=counts["released"],
            provider_used=provider_used,
            ceiling=self._p.ceiling,
            daily_limit=self._p.daily_limit,
        )

    def reserve(self, priority: str) -> int:
        """Reserve one request. Returns the reservation id, or raises BudgetExhaustedError."""
        self._check_independent()
        allowed = self.limit_for(priority)
        now = self._clock.now()
        day = utc_day(now)
        with transaction(self._conn):  # BEGIN IMMEDIATE: the check and the insert are atomic
            usage = self.usage(day)
            if usage.effective_used >= min(allowed, self._p.daily_limit):
                raise BudgetExhaustedError(
                    f"{self._p.name}: {priority} budget reached "
                    f"({usage.effective_used}/{allowed} today, ceiling {self._p.ceiling})"
                )
            cur = self._conn.execute(
                "INSERT INTO budget_reservations (source, utc_day, priority, reserved_at,"
                " lease_expires_at, state) VALUES (?, ?, ?, ?, ?, 'reserved')",
                (self._p.name, day, priority, now, now + RESERVATION_LEASE_SECONDS),
            )
            return int(cur.lastrowid or 0)

    def settle(self, reservation_id: int, *, sent: bool) -> None:
        """Mark a reservation as used (request was sent) or released (it wasn't)."""
        self._check_independent()
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE budget_reservations SET state = ?, settled_at = ?"
                " WHERE id = ? AND state = 'reserved'",
                ("used" if sent else "released", self._clock.now(), reservation_id),
            )

    def sweep_orphans(self) -> int:
        """Reservations left behind by a crash count as used. Returns how many were swept."""
        self._check_independent()
        with transaction(self._conn):
            cur = self._conn.execute(
                "UPDATE budget_reservations SET state = 'used', settled_at = ?"
                " WHERE source = ? AND state = 'reserved' AND lease_expires_at < ?",
                (self._clock.now(), self._p.name, self._clock.now()),
            )
            return cur.rowcount

    def observe(
        self, *, quota_limit: int | None, remaining: int | None, reset_in_s: int | None
    ) -> None:
        """Record what the provider says about our quota (from RateLimit-* headers)."""
        if remaining is None:
            return
        self._check_independent()
        now = self._clock.now()
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO budget_observations (source, observed_at, utc_day, quota_limit,"
                " remaining, reset_in_s) VALUES (?, ?, ?, ?, ?, ?)",
                (self._p.name, now, utc_day(now), quota_limit, remaining, reset_in_s),
            )
