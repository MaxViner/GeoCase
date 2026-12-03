"""Зоны как геометрические ограничения (TZ_ZONE_CHANNELS §2).

Пакет не зависит от движка: движок импортирует его, а не наоборот.
"""

from app.core.zone.schema import ZONE_KINDS, band_geometry, normalize_zone, zone_from_evidence

__all__ = [
    "ZONE_KINDS",
    "band_geometry",
    "normalize_zone",
    "zone_from_evidence",
]
