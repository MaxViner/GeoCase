"""Проверка топонимов и адресов по справочнику Nominatim.

Перед заведением улики ``place_mention``/``address`` текст сверяется с
OSM. Результат:
- ``confirmed`` — точка нашлась, в details попадают точность (city /
  town / village / street …), координаты и подпись;
- ``unknown`` — справочник ответил, но ничего не нашёл: улика не должна
  порождать гипотезу R2;
- ``unavailable`` — сервис недоступен или исчерпан лимит запросов:
  улика остаётся с пониженным весом и пометкой «не проверено».

Кэш и ограничение частоты — общие на процесс: один и тот же топоним
не запрашивается повторно, а Nominatim не получает больше одного
запроса в секунду.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from threading import RLock

from app.config import (
    NOMINATIM_MAX_LOOKUPS,
    NOMINATIM_MIN_INTERVAL,
    NOMINATIM_TIMEOUT,
    NOMINATIM_UNAVAILABLE_COOLDOWN,
    NOMINATIM_URL,
)


PRECISION = (
    "city",
    "town",
    "village",
    "hamlet",
    "suburb",
    "neighbourhood",
    "road",
    "street",
    "locality",
    "farm",
    "isolated_dwelling",
)

_CACHE: dict[str, dict] = {}
_LOCK = RLock()
_LAST_REQUEST_AT = 0.0
_UNAVAILABLE_UNTIL = 0.0


def reset_cache() -> None:
    """Сбросить кэш и «предохранитель» (для тестов и повторных прогонов)."""

    global _LAST_REQUEST_AT, _UNAVAILABLE_UNTIL

    with _LOCK:
        _CACHE.clear()
        _LAST_REQUEST_AT = 0.0
        _UNAVAILABLE_UNTIL = 0.0


def _key(text: str) -> str:
    return " ".join(str(text or "").casefold().split())


def _precision(payload: dict) -> str:
    value = str(
        payload.get("addresstype")
        or payload.get("type")
        or ""
    ).casefold()

    return value if value in PRECISION else value or "unknown"


def _wait_for_slot() -> None:
    global _LAST_REQUEST_AT

    with _LOCK:
        now = time.monotonic()
        wait = NOMINATIM_MIN_INTERVAL - (now - _LAST_REQUEST_AT)

    if wait > 0:
        time.sleep(wait)

    with _LOCK:
        _LAST_REQUEST_AT = time.monotonic()


def _request(query: str) -> list[dict]:
    params = urllib.parse.urlencode({
        "q": query,
        "format": "jsonv2",
        "limit": 1,
        "addressdetails": 1,
        "accept-language": "ru",
    })
    request = urllib.request.Request(
        f"{NOMINATIM_URL}?{params}",
        headers={
            "User-Agent": (
                "video-service/1.0 (local video evidence; "
                "contact: local-user)"
            ),
        },
    )

    with urllib.request.urlopen(
        request,
        timeout=NOMINATIM_TIMEOUT,
    ) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if isinstance(payload, list):
        return payload

    return []


class NominatimValidator:
    """Валидатор с кэшем, rate-limit и предохранителем недоступности."""

    def __init__(
        self,
        *,
        max_lookups: int = NOMINATIM_MAX_LOOKUPS,
    ) -> None:
        self.max_lookups = max(0, int(max_lookups))
        self.lookups = 0
        self.unavailable = 0
        self.skipped = 0

    def validate(self, text: str) -> dict:
        global _UNAVAILABLE_UNTIL

        query = " ".join(str(text or "").split())

        if len(query) < 5:
            return {"status": "unknown", "reason": "слишком короткий текст"}

        key = _key(query)

        with _LOCK:
            cached = _CACHE.get(key)

            if cached is not None:
                return dict(cached)

            if time.monotonic() < _UNAVAILABLE_UNTIL:
                self.unavailable += 1

                return {
                    "status": "unavailable",
                    "reason": "сервис недавно не отвечал",
                }

        if self.lookups >= self.max_lookups:
            self.skipped += 1

            return {
                "status": "unavailable",
                "reason": "исчерпан лимит проверок",
            }

        self.lookups += 1
        _wait_for_slot()

        try:
            payload = _request(query)

        except Exception as error:  # noqa: BLE001
            self.unavailable += 1

            with _LOCK:
                _UNAVAILABLE_UNTIL = (
                    time.monotonic() + NOMINATIM_UNAVAILABLE_COOLDOWN
                )

            return {
                "status": "unavailable",
                "reason": str(error)[:200],
            }

        result = self._result(payload)

        with _LOCK:
            _CACHE[key] = dict(result)

        return result

    def _result(self, payload: list[dict]) -> dict:
        if not payload:
            return {"status": "unknown", "reason": "не найдено"}

        item = payload[0]

        try:
            latitude = float(item["lat"])
            longitude = float(item["lon"])

        except (KeyError, TypeError, ValueError):
            return {"status": "unknown", "reason": "ответ без координат"}

        return {
            "status": "confirmed",
            "precision": _precision(item),
            "lat": latitude,
            "lon": longitude,
            "display_name": str(item.get("display_name") or ""),
        }

    def note(self) -> str:
        if self.unavailable or self.skipped:
            return (
                "Nominatim недоступен или исчерпан лимит: "
                f"не проверено улик — {self.unavailable + self.skipped}."
            )

        return ""


__all__ = ["NominatimValidator", "reset_cache"]
