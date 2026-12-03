"""4.2 Рельеф: предвычисленный DEM-профиль → зона уклона.

Данные — заранее нарезанный профиль уклона (SRTM 90m) по тестовому
региону, без rasterio/pyproj в рантайме. Кадр с плоским горизонтом
несовместим с холмистой местностью: такая зона понижает правдоподобие
гипотез в ячейках с уклоном выше порога (и наоборот — горы на
горизонте исключают равнинные ячейки).

ТЗ §4.2 приёмка: кадр с плоским горизонтом понижает правдоподобие
гипотез в области с уклоном выше порога.
"""

from __future__ import annotations

import json
from pathlib import Path

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "relief_tver.json"
)

_table = None

# Порог: уклон выше — «холмисто», ниже — «плоско».
SLOPE_HILLY_DEG = 4.0
RELIEF_HILLY_M = 70.0

# Ключ slope_class → ожидание горизонта.
CLASS_FLAT = {"flat", "gentle"}
CLASS_HILLY = {"hilly", "mountain"}


def _load() -> dict | None:
    global _table

    if _table is not None:
        return _table

    try:
        _table = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _table = None

    return _table


def relief_table() -> dict | None:
    return _load()


def _horizon_flatness(metrics: dict, scene_classes=None) -> bool | None:
    """Плоский ли горизонт по метрикам/сцене.

    True — плоско (мало вертикальных перепадов, нет гор/холмов в
    классах); False — холмисто/горы; None — не определить.
    """

    classes = {str(c).strip().casefold() for c in (scene_classes or [])}

    if any(k in classes for k in ("mountain", "hill", "hills", "cliff", "гор", "холм", "склон")):
        return False

    # Эвристика по метрикам: высокий горизонт + низкая плотность
    # рёбер в верхней части = открытая равнина.
    horizon = float(metrics.get("horizon_ratio") or 0.0)
    upper_texture = float(metrics.get("upper_texture") or 0.0)

    if horizon == 0.0 and upper_texture == 0.0:
        return None

    if upper_texture < 14.0:
        return True

    return None


def _cells_matching(flat: bool) -> list[dict]:
    table = _load()

    if not table:
        return []

    matched = []

    for cell in table.get("cells") or []:
        cls = str(cell.get("slope_class") or "")
        slope = float(cell.get("mean_slope_deg") or 0.0)
        relief = float(cell.get("max_relief_m") or 0.0)
        is_hilly = cls in CLASS_HILLY or slope >= SLOPE_HILLY_DEG or relief >= RELIEF_HILLY_M

        if flat and not is_hilly:
            matched.append(cell)
        elif not flat and is_hilly:
            matched.append(cell)

    return matched


def relief_zone(
    metrics: dict,
    scene_classes=None,
    *,
    confidence: float = 0.5,
) -> dict | None:
    """Polygon-зона рельефа, совместимого с горизонтом кадра.

    Плоский горизонт → объединение равнинных ячеек; горы → холмистые.
    None, если горизонт не определить или нет данных.
    """

    flat = _horizon_flatness(metrics or {}, scene_classes)

    if flat is None:
        return None

    cells = _cells_matching(flat)

    if not cells:
        return None

    bboxes = [c["bbox"] for c in cells if c.get("bbox")]

    if not bboxes:
        return None

    lat_min = min(b[0] for b in bboxes)
    lat_max = max(b[1] for b in bboxes)
    lon_min = min(b[2] for b in bboxes)
    lon_max = max(b[3] for b in bboxes)

    ring = [
        [lon_min, lat_min],
        [lon_max, lat_min],
        [lon_max, lat_max],
        [lon_min, lat_max],
        [lon_min, lat_min],
    ]

    label = "Равнинный рельеф" if flat else "Холмистый/горный рельеф"

    return {
        "kind": "polygon",
        "geometry": {"type": "Polygon", "coordinates": [ring]},
        "time_window": None,
        "confidence": round(confidence, 2),
        "source_table": "relief:srtm90",
        "hard": False,
        "label": label,
        "implies": {
            "region": [lat_min, lat_max, lon_min, lon_max],
            "notes": f"{label}: {len(cells)} ячеек",
        },
    }


def slope_penalty(lat: float, lon: float, expect_flat: bool) -> float | None:
    """Штраф гипотезе: её точка в несовместимой по уклону ячейке.

    Возвращает >0 (штраф) при конфликте, 0 при совместимости, None
    если точка вне известных ячеек.
    """

    table = _load()

    if not table:
        return None

    for cell in table.get("cells") or []:
        bbox = cell.get("bbox")

        if not bbox or len(bbox) < 4:
            continue

        if not (bbox[0] <= lat <= bbox[1] and bbox[2] <= lon <= bbox[3]):
            continue

        slope = float(cell.get("mean_slope_deg") or 0.0)
        is_hilly = slope >= SLOPE_HILLY_DEG

        if expect_flat and is_hilly:
            return slope
        if not expect_flat and not is_hilly:
            return SLOPE_HILLY_DEG - slope

        return 0.0

    return None


__all__ = [
    "relief_table",
    "relief_zone",
    "slope_penalty",
    "SLOPE_HILLY_DEG",
    "RELIEF_HILLY_M",
]
