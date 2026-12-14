"""Tiny in-process token-bucket limiter (per key, e.g. client IP)."""
from __future__ import annotations

import time
from typing import Callable, Dict, Tuple


class TokenBucket:
    """``per_minute`` tokens per key; refilled continuously; burst equals ``per_minute``."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000):
        if per_minute <= 0:
            raise ValueError("per_minute must be positive")
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0
        self._clock = clock
        self._max_keys = max_keys
        self._buckets: Dict[str, Tuple[float, float]] = {}  # key -> (tokens, last)

    def _peek(self, key: str, now: float) -> float:
        tokens, last = self._buckets.get(key, (self.capacity, now))
        return min(self.capacity, tokens + max(0.0, now - last) * self.rate)

    def allow(self, key: str, cost: float = 1.0) -> bool:
        now = self._clock()
        tokens = self._peek(key, now)
        if tokens >= cost:
            self._buckets[key] = (tokens - cost, now)
            ok = True
        else:
            self._buckets[key] = (tokens, now)
            ok = False
        if len(self._buckets) > self._max_keys:
            self._prune(now)
        return ok

    def retry_after(self, key: str, cost: float = 1.0) -> float:
        """Seconds until ``cost`` tokens are available (0 when available now)."""
        tokens = self._peek(key, self._clock())
        return 0.0 if tokens >= cost else (cost - tokens) / self.rate

    def _prune(self, now: float) -> None:
        full = [k for k in self._buckets if self._peek(k, now) >= self.capacity]
        for k in full:
            del self._buckets[k]
        if len(self._buckets) > self._max_keys:  # still too many: drop oldest
            for k in sorted(self._buckets, key=lambda k: self._buckets[k][1])[: len(self._buckets) - self._max_keys]:
                del self._buckets[k]
