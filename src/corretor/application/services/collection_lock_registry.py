from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class CollectionLockRegistry:
    """Locks não bloqueantes por seguradora, compartilhados no processo."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def _lock_for(self, slug: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(slug, threading.Lock())

    @contextmanager
    def hold(self, slug: str) -> Iterator[bool]:
        lock = self._lock_for(slug)
        acquired = lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()


DEFAULT_COLLECTION_LOCKS = CollectionLockRegistry()

__all__ = ["CollectionLockRegistry", "DEFAULT_COLLECTION_LOCKS"]
