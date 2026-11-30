"""TTL-кэш с ограничением размера.

Заменяет самодельные OrderedDict-кэши в ghost-модуле: TTL, LRU-вытеснение
и единый интерфейс get/set.
"""

from __future__ import annotations

import time
from collections import OrderedDict


class TTLCache:
    def __init__(self, ttl: float = 600.0, limit: int = 128) -> None:
        self.ttl = float(ttl)
        self.limit = max(1, int(limit))
        self._data: OrderedDict = OrderedDict()

    def get(self, key, default=None):
        entry = self._data.get(key)

        if entry is None:
            return default

        stored_at, value = entry

        if time.monotonic() - stored_at >= self.ttl:
            self._data.pop(key, None)
            return default

        self._data.move_to_end(key)

        return value

    def set(self, key, value) -> None:
        self._data[key] = (time.monotonic(), value)
        self._data.move_to_end(key)

        while len(self._data) > self.limit:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


__all__ = ["TTLCache"]
