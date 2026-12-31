from __future__ import annotations

import math
import threading
import time
from collections import deque


class LoginRateLimiter:
    """Janela deslizante simples de tentativas de login por cliente."""

    def __init__(self, max_attempts: int, window_seconds: int) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        failures = self._failures.get(key)
        if failures is None:
            return deque()
        cutoff = now - self.window_seconds
        while failures and failures[0] <= cutoff:
            failures.popleft()
        if not failures:
            self._failures.pop(key, None)
            return deque()
        return failures

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Retorna segundos restantes de bloqueio (0 quando permitido)."""
        current = time.monotonic() if now is None else now
        with self._lock:
            failures = self._prune(key, current)
            if len(failures) < self.max_attempts:
                return 0
            return max(1, math.ceil(failures[0] + self.window_seconds - current))

    def record_failure(self, key: str, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            failures = self._prune(key, current)
            failures.append(current)
            self._failures[key] = failures
            if len(failures) < self.max_attempts:
                return 0
            return max(1, math.ceil(failures[0] + self.window_seconds - current))

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


__all__ = ["LoginRateLimiter"]
