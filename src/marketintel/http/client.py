"""The HTTP client every provider adapter uses: budget, pacing, retries and logging in one place.

How it works
------------
For every *attempt* (first try or retry), :meth:`ApiClient.get_json`:

1. **reserves** one request from the daily budget (refused means ``BudgetExhaustedError``);
2. **waits** for a per-minute token;
3. **sends** the request with a descriptive User-Agent (providers require one) and the API key
   in a header, never in the URL;
4. **settles** the reservation as used, records the provider's ``RateLimit-*`` headers, and
   writes one ``fetch_log`` row (endpoint, params, status, timing, never the key);
5. **decides**:

   - 2xx with valid JSON: return it.
   - 404: ``NotFoundError``. No retry; the game is unknown or hidden.
   - 401/403: ``UnauthorizedError``. No retry; the run should stop.
   - 429: wait ``Retry-After`` and retry, unless the *daily* quota is spent or the wait is
     unreasonably long, in which case ``RateLimitedError``.
   - 5xx, timeouts, connection errors, malformed JSON: retry with **exponential backoff and
     full jitter** (a random wait between 0 and base·2^(attempt-1), capped). Jitter stops many
     clients from retrying in lockstep. If every attempt fails: ``TransientError`` or
     ``BadResponseError``.
   - any other 4xx: ``BadResponseError`` (our request is wrong; retrying won't fix it).

Two more rules hold for every provider:

* **No cookies.** Anything a provider sets is thrown away after each response, so no request
  ever carries a session, and certainly never a login.
* **The provider's own window is respected.** Some providers report a per-minute window for
  each endpoint (``x-ratelimit-remaining`` / ``x-ratelimit-reset``). When it is nearly used up, the
  next request waits for the reset instead of running into a 429.

Network access is injected as an ``httpx`` *transport*. Tests and the synthetic demo plug in a
fake vendor (``httpx.MockTransport``), so the whole path above runs without the internet.
"""

from __future__ import annotations

import json
import random
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

import httpx

from marketintel.db import repo
from marketintel.http.budget import BudgetGuard
from marketintel.http.ratelimit import TokenBucket
from marketintel.sources.base import (
    BadResponseError,
    NotFoundError,
    RateLimitedError,
    TransientError,
    UnauthorizedError,
)
from marketintel.timeutil import Clock

MAX_RETRY_AFTER_WAIT = 120.0  # seconds we're willing to wait out a 429 inside one run
WINDOW_LOW_WATER = 2  # requests left in the provider's window at which we wait for its reset


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4
    backoff_base: float = 1.0
    backoff_cap: float = 30.0


def _int_header(headers: httpx.Headers, name: str) -> int | None:
    value = headers.get(name)
    if value is None:
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


def redact(text: str, secret: str | None) -> str:
    """Remove a secret from text before it is logged or shown."""
    if secret:
        text = text.replace(secret, "***")
    return text


class ApiClient:
    def __init__(
        self,
        *,
        source: str,
        base_url: str,
        user_agent: str,
        conn: sqlite3.Connection,
        budget: BudgetGuard,
        limiter: TokenBucket,
        clock: Clock,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
        rng: random.Random | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.source = source
        self._conn = conn
        self._budget = budget
        self._limiter = limiter
        self._clock = clock
        self._retry = retry or RetryPolicy()
        self._rng = rng or random.Random()
        self._key = api_key
        headers = {"User-Agent": user_agent, "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._http = httpx.Client(
            base_url=base_url, headers=headers, transport=transport, timeout=timeout
        )
        self.requests_sent = 0  # attempts actually sent (for run statistics)
        self._window_pause = 0.0  # seconds to wait before the next request (provider's window)

    def close(self) -> None:
        self._http.close()

    def _backoff(self, attempt: int) -> float:
        ceiling = min(self._retry.backoff_cap, self._retry.backoff_base * (2 ** (attempt - 1)))
        return self._rng.uniform(0, ceiling)

    def get_json(
        self, path: str, params: dict[str, Any] | None, *, priority: str, run_id: int | None
    ) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        last_error: Exception | None = None
        for attempt in range(1, self._retry.max_attempts + 1):
            reservation = self._budget.reserve(priority)  # may raise BudgetExhaustedError
            if self._window_pause > 0:
                self._clock.sleep(self._window_pause)
                self._window_pause = 0.0
            self._limiter.acquire()
            started_wall = time.perf_counter()
            requested_at = self._clock.now()
            status: int | None = None
            remaining: int | None = None
            error: str | None = None
            response: httpx.Response | None = None
            try:
                response = self._http.get(path, params=params)
                status = response.status_code
            except httpx.TimeoutException as exc:
                error = f"timeout: {exc.__class__.__name__}"
            except httpx.TransportError as exc:
                error = f"transport: {exc.__class__.__name__}: {redact(str(exc), self._key)}"
            finally:
                # A request that may have reached the provider counts against the quota.
                self._budget.settle(reservation, sent=True)
                self.requests_sent += 1
            duration_ms = int((time.perf_counter() - started_wall) * 1000)

            if response is not None:
                remaining = _int_header(response.headers, "RateLimit-Remaining")
                self._budget.observe(
                    quota_limit=_int_header(response.headers, "RateLimit-Limit"),
                    remaining=remaining,
                    reset_in_s=_int_header(response.headers, "RateLimit-Reset"),
                )
                if remaining is None:
                    # A per-minute window. Logged so a later 429 can be explained; it is
                    # deliberately not given to the daily budget, which counts per day.
                    remaining = _int_header(response.headers, "x-ratelimit-remaining")
                self._note_window(response.headers)
                self._http.cookies.clear()  # never carry a cookie into the next request

            outcome, payload, wait = self._classify(response, error)
            repo.log_fetch(
                self._conn,
                run_id=run_id,
                source=self.source,
                endpoint=path,
                params=params,
                requested_at=requested_at,
                attempt=attempt,
                http_status=status,
                ok=outcome == "ok",
                error=None if outcome == "ok" else redact(str(payload), self._key)[:500],
                duration_ms=duration_ms,
                ratelimit_remaining=remaining,
            )

            if outcome == "ok":
                return payload
            if outcome == "fatal":
                assert isinstance(payload, Exception)
                raise payload
            # outcome == "retry"
            last_error = payload if isinstance(payload, Exception) else TransientError(str(payload))
            if attempt < self._retry.max_attempts:
                self._clock.sleep(wait if wait is not None else self._backoff(attempt))

        if isinstance(last_error, BadResponseError | RateLimitedError):
            raise last_error
        raise TransientError(
            f"{path}: gave up after {self._retry.max_attempts} attempts: {last_error}"
        )

    def _note_window(self, headers: httpx.Headers) -> None:
        """Remember to wait when the provider's own per-minute window is nearly used up."""
        remaining = _int_header(headers, "x-ratelimit-remaining")
        if remaining is None or remaining > WINDOW_LOW_WATER:
            return
        reset = _int_header(headers, "x-ratelimit-reset") or 1
        self._window_pause = float(min(max(reset, 1), MAX_RETRY_AFTER_WAIT))

    def _classify(
        self, response: httpx.Response | None, transport_error: str | None
    ) -> tuple[str, Any, float | None]:
        """Turn one attempt's result into ('ok'|'retry'|'fatal', payload_or_error, wait_seconds)."""
        if response is None:
            return "retry", TransientError(transport_error or "no response"), None
        status = response.status_code
        if 200 <= status < 300:
            try:
                return "ok", response.json(), None
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                return (
                    "retry",
                    BadResponseError(f"malformed JSON from {response.url.path}: {exc}"),
                    None,
                )
        body = self._error_body(response)
        message = f"HTTP {status} {body.get('code', '')} {body.get('message', '')}".strip()
        if status == 404:
            return "fatal", NotFoundError(message), None
        if status == 403 and body.get("code") == "forbidden":
            # Not an auth failure: the request is outside our plan (e.g. history beyond max_days).
            return "fatal", BadResponseError(f"{message} (max_days={body.get('max_days')})"), None
        if status in (401, 403):
            return "fatal", UnauthorizedError(message), None
        if status == 429:
            retry_after = _int_header(response.headers, "Retry-After")
            if retry_after is None and isinstance(body.get("retry_after"), int | float):
                retry_after = int(body["retry_after"])
            window = body.get("window")
            if window == "day" or retry_after is None or retry_after > MAX_RETRY_AFTER_WAIT:
                return "fatal", RateLimitedError(message, retry_after=retry_after), None
            return "retry", RateLimitedError(message, retry_after=retry_after), float(retry_after)
        if status >= 500:
            return "retry", TransientError(message), None
        return "fatal", BadResponseError(message), None

    @staticmethod
    def _error_body(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            return dict(data["error"])
        # Another common shape: {"errors": [{"code": 0, "message": "..."}]}
        if isinstance(data, dict) and isinstance(data.get("errors"), list) and data["errors"]:
            first = data["errors"][0]
            if isinstance(first, dict):
                return dict(first)
        return {}
