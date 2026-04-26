"""Sliding-window rate limiter keyed by API key hash."""
from __future__ import annotations

import time
from collections import deque

from fastapi import HTTPException


class RateLimiter:
    def __init__(self, requests_per_minute: int = 60) -> None:
        self._rpm = requests_per_minute
        self._windows: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        """Raise 429 if the key has exceeded requests_per_minute in the last 60s."""
        now = time.monotonic()
        window = self._windows.setdefault(key, deque())
        cutoff = now - 60.0
        while window and window[0] < cutoff:
            window.popleft()
        if len(window) >= self._rpm:
            raise HTTPException(status_code=429, detail="Rate limit exceeded")
        window.append(now)
