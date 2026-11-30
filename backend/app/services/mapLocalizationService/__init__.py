"""Привязка к карте: финальная стадия поиска места съёмки.

Пакет превращает собранные улики в поля ввода для карта-сервиса и
выдаёт результат: координаты съёмки (в идеале) или область поиска
(в худшем случае) с ранжированными точками-кандидатами и планом
ручной проверки.

Слои:
- ``inputs``  — автозаполнение полей из результатов этапов;
- ``priors``  — априорная рамка и широтные полосы;
- ``geocode`` — сеть: Nominatim и Overpass (деградирует честно);
- ``engine``  — чистое ядро: точка или область, уверенность, GeoJSON;
- ``stage``   — обёртка пайплайна;
- ``recount`` — пересчёт по полям из UI (API без перезапуска видео).
"""

from __future__ import annotations

from app.services.mapLocalizationService.engine import localize
from app.services.mapLocalizationService.geocode import geocode
from app.services.mapLocalizationService.inputs import collect_inputs
from app.services.mapLocalizationService.priors import build_priors
from app.services.mapLocalizationService.stage import (
    extract_map_localization,
)

__all__ = [
    "build_priors",
    "collect_inputs",
    "extract_map_localization",
    "geocode",
    "localize",
]
