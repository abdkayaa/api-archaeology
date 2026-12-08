"""A small HTTP client for jobs that must finish without hammering a host.

Pieces that matter in practice: a per-host token bucket, retries with full
jitter, Retry-After support, idempotency-aware retry, and a request budget so
a runaway loop stops by itself. Logging is the caller's job; this module never
stores request bodies.
"""

from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import urlsplit

DEFAULT_USER_AGENT = (
    "api-archaeology/0.1 (+https://github.com/abdkayaa/api-archaeology)"
)
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS", "TRACE"})
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class BudgetExceeded(RuntimeError):
    """The request budget is spent; stop the job."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"request budget of {limit} is spent")
        self.limit = limit


class RetryExhausted(RuntimeError):
    """A retryable failure survived every attempt."""

    def __init__(self, method: str, url: str, status: int | None, attempts: int) -> None:
        super().__init__(f"{method} {url} failed after {attempts} attempts (last status {status})")
        self.method = method
        self.url = url
        self.status = status
        self.attempts = attempts


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes
    url: str = ""

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class Transport(Protocol):
    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Response: ...


class UrllibTransport:
    """Default transport. Raises only on network failures; HTTP errors are responses."""

    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Response:
        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return Response(
                    status=int(response.status),
                    headers={key.lower(): value for key, value in response.headers.items()},
                    body=response.read(),
                    url=response.geturl(),
                )
        except urllib.error.HTTPError as exc:
            return Response(
                status=int(exc.code),
                headers={key.lower(): value for key, value in exc.headers.items()},
                body=exc.read(),
                url=url,
            )


class TokenBucket:
    """Thread-safe token bucket; ``acquire`` sleeps just long enough."""

    def __init__(
        self,
        rate: float,
        burst: int | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate <= 0:
            raise ValueError("rate must be positive")
        self.rate = float(rate)
        self.capacity = float(burst if burst is not None else max(1, int(rate)))
        self._tokens = self.capacity
        self._last = clock()
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()

    def acquire(self, tokens: float = 1.0) -> None:
        if tokens <= 0:
            raise ValueError("tokens must be positive")
        while True:
            with self._lock:
                now = self._clock()
                elapsed = max(0.0, now - self._last)
                self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                self._last = now
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return
                wait = (tokens - self._tokens) / self.rate
            self._sleep(wait)


class Budget:
    """Hard stop after ``limit`` requests, shared across threads."""

    def __init__(self, limit: int) -> None:
        if limit < 0:
            raise ValueError("limit must be non-negative")
        self.limit = limit
        self._used = 0
        self._lock = threading.Lock()

    @property
    def used(self) -> int:
        with self._lock:
            return self._used

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def spend(self) -> bool:
        with self._lock:
            if self._used >= self.limit:
                return False
            self._used += 1
            return True


def _retry_after(headers: Mapping[str, str]) -> float | None:
    raw = next((value for key, value in headers.items() if key.lower() == "retry-after"), None)
    if raw is None:
        return None
    raw = raw.strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    return max(0.0, moment.timestamp() - time.time())


class ResilientClient:
    """Per-host throttling + bounded retries for a single job."""

    def __init__(
        self,
        *,
        transport: Transport | None = None,
        retries: int = 4,
        base_delay: float = 0.5,
        max_delay: float = 30.0,
        timeout: float = 20.0,
        rate_per_host: float = 2.0,
        burst_per_host: int = 4,
        budget: Budget | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        if retries < 0:
            raise ValueError("retries must be non-negative")
        self.transport = transport or UrllibTransport()
        self.retries = retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.timeout = timeout
        self.rate_per_host = rate_per_host
        self.burst_per_host = burst_per_host
        self.budget = budget
        self.user_agent = user_agent
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._limiters: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def _limiter_for(self, host: str) -> TokenBucket:
        with self._lock:
            limiter = self._limiters.get(host)
            if limiter is None:
                limiter = TokenBucket(
                    self.rate_per_host,
                    self.burst_per_host,
                    sleep=self._sleep,
                )
                self._limiters[host] = limiter
            return limiter

    def _delay(self, attempt: int) -> float:
        ceiling = min(self.max_delay, self.base_delay * (2**attempt))
        return self._rng.uniform(0.0, ceiling)

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        idempotent: bool | None = None,
    ) -> Response:
        method = method.upper()
        host = (urlsplit(url).hostname or "").lower()
        retry_allowed = (
            method in IDEMPOTENT_METHODS if idempotent is None else bool(idempotent)
        )

        sent_headers = {"User-Agent": self.user_agent}
        sent_headers.update(headers or {})

        last_status: int | None = None
        for attempt in range(self.retries + 1):
            if self.budget is not None and not self.budget.spend():
                raise BudgetExceeded(self.budget.limit)

            self._limiter_for(host).acquire()
            try:
                response = self.transport.send(method, url, sent_headers, body, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError):
                if not retry_allowed or attempt == self.retries:
                    raise
                self._sleep(self._delay(attempt))
                continue

            last_status = response.status
            if response.status in RETRY_STATUS:
                if not retry_allowed or attempt == self.retries:
                    raise RetryExhausted(method, url, response.status, attempt + 1)
                wait = _retry_after(response.headers)
                self._sleep(self._delay(attempt) if wait is None else min(wait, self.max_delay))
                continue

            return response

        raise RetryExhausted(method, url, last_status, self.retries + 1)
