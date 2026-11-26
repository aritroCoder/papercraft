"""Process-wide provider admission, cooldowns and latency-aware routing."""

import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from threading import Condition

from papercraft.metadata_providers import PROVIDERS


class ProviderUnavailable(Exception):
    pass


@dataclass
class Health:
    active: int = 0
    next_request: float = 0
    blocked_until: float = 0
    rate_limited_until: float = 0
    failures: int = 0
    latency: float = 0.2


class ProviderScheduler:
    def __init__(self, interval=None):
        self.condition = Condition()
        self._flights = set()
        self.health = {name: Health() for name in PROVIDERS}
        self.concurrency = {name: spec[3] for name, spec in PROVIDERS.items()}
        self.intervals = {
            name: spec[2] if interval is None else interval for name, spec in PROVIDERS.items()
        }

    @contextmanager
    def single_flight(self, key, check_cancel):
        with self.condition:
            while key in self._flights:
                check_cancel()
                self.condition.wait(0.1)
            check_cancel()
            self._flights.add(key)
        try:
            yield
        finally:
            with self.condition:
                self._flights.remove(key)
                self.condition.notify_all()

    def rank(self, providers, *, queued=None, extra=None):
        queued, extra = queued or {}, extra or {}
        with self.condition:
            now = time.monotonic()
            return sorted(
                providers,
                key=lambda name: (
                    max(self.health[name].blocked_until, self.health[name].next_request, now)
                    - now
                    + self.health[name].active / self.concurrency[name] * self.health[name].latency
                    + queued.get(name, 0)
                    * max(self.intervals[name], self.health[name].latency / self.concurrency[name])
                    + extra.get(name, 0) * self.health[name].latency,
                    list(PROVIDERS).index(name),
                ),
            )

    def available(self, provider):
        with self.condition:
            return self.health[provider].blocked_until <= time.monotonic()

    @contextmanager
    def slot(self, provider, check_cancel):
        with self.condition:
            state = self.health[provider]
            while True:
                check_cancel()
                now = time.monotonic()
                if state.blocked_until > now:
                    raise ProviderUnavailable(f"{PROVIDERS[provider][1]} is cooling down.")
                delay = state.next_request - now
                if state.active < self.concurrency[provider] and delay <= 0:
                    state.active += 1
                    state.next_request = now + self.intervals[provider]
                    break
                self.condition.wait(min(0.1, max(0.001, delay)) if delay > 0 else 0.1)
        started = time.monotonic()
        try:
            yield
        finally:
            with self.condition:
                state.active -= 1
                state.latency = 0.8 * state.latency + 0.2 * (time.monotonic() - started)
                self.condition.notify_all()

    def limits(self, provider, response):
        with self.condition:
            try:
                ceiling = 1 if provider in {"arxiv", "pubmed"} else 16
                self.concurrency[provider] = max(
                    1, min(ceiling, int(response.headers["x-concurrency-limit"]))
                )
            except (KeyError, ValueError):
                pass
            try:
                period = float(response.headers["x-rate-limit-interval"].removesuffix("s"))
                limit = float(response.headers["x-rate-limit-limit"])
                if period > 0 and limit > 0:
                    floor = PROVIDERS[provider][2] if provider in {"arxiv", "pubmed"} else 0.01
                    self.intervals[provider] = max(floor, period / limit)
            except (KeyError, ValueError):
                pass
            self.condition.notify_all()

    def fail(self, provider, response=None):
        with self.condition:
            state = self.health[provider]
            state.failures += 1
            delay = min(300, 2 ** min(state.failures, 8))
            value = response.headers.get("Retry-After", "") if response is not None else ""
            try:
                delay = max(delay, float(value))
            except ValueError:
                try:
                    date = parsedate_to_datetime(value)
                    delay = max(delay, (date - datetime.now(UTC)).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    pass
            state.blocked_until = max(state.blocked_until, time.monotonic() + max(0, delay))
            if response is not None and response.status_code == 429:
                state.rate_limited_until = state.blocked_until
            self.condition.notify_all()

    def next_rate_limit_expiry(self):
        with self.condition:
            now = time.monotonic()
            return min(
                (
                    state.rate_limited_until
                    for state in self.health.values()
                    if state.rate_limited_until > now
                ),
                default=0,
            )

    def success(self, provider):
        with self.condition:
            self.health[provider].failures = 0


# Reading, Explore and preview resolvers share the same service budgets. Explicit
# intervals create isolated schedulers for deterministic tests and offline tools.
SHARED_SCHEDULER = ProviderScheduler()
