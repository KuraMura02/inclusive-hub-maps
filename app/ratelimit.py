"""Simple in-memory sliding-window rate limiter (per key, e.g. client IP + route)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, max_per_minute: int, *, now: float | None = None) -> bool:
        if max_per_minute <= 0:
            return True
        t = time.monotonic() if now is None else now
        window = 60.0
        with self._lock:
            q = self._hits[key]
            while q and (t - q[0]) > window:
                q.popleft()
            if len(q) >= max_per_minute:
                return False
            q.append(t)
            return True
