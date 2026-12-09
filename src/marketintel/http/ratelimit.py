"""Per-minute pacing (token bucket) that can never exceed the provider's window limit.

How it works
------------
A token bucket holds up to ``capacity`` tokens and refills at ``rate`` tokens a second. Each
request takes a token; with none left we wait until one refills.

The subtle part: in *any* 60-second window a token bucket allows up to
``capacity + rate x 60`` requests, the burst plus the refill. A naive bucket with
``capacity = rate x 60 = limit`` can therefore send **twice** the limit inside one sliding window.
Our first smoke test did exactly that: the provider saw 61 requests in 60 s and answered 429.
So we size the bucket to satisfy::

    capacity + rate x 60 <= per_minute

with a small burst (``capacity = per_minute / 6``) and the rest spread evenly. For CCUCheck's 60/min
that is a burst of 10, then 50/min. That is slightly slower than the maximum, but it never gets
throttled, which matters more because throttled attempts still cost budget.

The daily quota is a separate concern, handled by ``budget.py``.
"""

from __future__ import annotations

from marketintel.timeutil import Clock


class TokenBucket:
    def __init__(self, per_minute: int, clock: Clock) -> None:
        if per_minute <= 0:
            raise ValueError("per_minute must be positive")
        self.capacity = float(max(1, per_minute // 6))
        self.rate = (per_minute - self.capacity) / 60.0  # tokens per second
        if self.rate <= 0:  # tiny limits: no burst beyond one request
            self.capacity = 1.0
            self.rate = max(per_minute - 1, 1) / 60.0
        self._tokens = self.capacity
        self._clock = clock
        self._last = float(clock.now())

    def _refill(self) -> None:
        now = float(self._clock.now())
        if now > self._last:
            self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
            self._last = now

    def acquire(self) -> float:
        """Take one token, waiting if needed. Returns how long we waited (seconds)."""
        self._refill()
        waited = 0.0
        while self._tokens < 1.0:
            wait = (1.0 - self._tokens) / self.rate
            # Clocks tick in whole seconds, so wait at least 1 s to guarantee progress.
            wait = max(wait, 1.0)
            self._clock.sleep(wait)
            waited += wait
            self._refill()
        self._tokens -= 1.0
        return waited
