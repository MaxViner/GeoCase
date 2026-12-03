"""5.4 Храмы: стиль из кадра + датировка OSM → point-зона.

Храм — самая привязанная постройка в кадре: он стоит на месте и
датирован. Визуальный стиль (шатёр, пятиглавие, классицизмовый
портик, кирпичная эклектика, золотые главы реставрации, руина без
куполов) даёт развилку по эпохам, а Overpass подтверждает, что
храм рядом с кандидатом действительно существует и когда он
построен. Точка ставится в сам храм: это самое сильное сужение
канала после км-столба.

ТЗ §5.4 приёмка: таблица стилей заведена; храм с датировкой
даёт point-зону; канал не сильнее 0.6 (храмы переносят и
копируют). Окно постройки — НЕ time_window съёмки: оно живёт в
implies.era, иначе руина 1930-х конфликтовала бы с любым видео.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from app.config import MAP_SEARCH_OVERPASS_URLS
from app.services.ghostMapService.common.http import HttpError, request_json

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "church_styles.json"
)

_table = None

# Таймаут Overpass и радиус поиска храмов вокруг кандидата (метры).
OVERPASS_TIMEOUT = 30
SEARCH_RADIUS_M = 30_000

# Канал по ТЗ слабее 0.6 не заякоривается.
MAX_CONFIDENCE = 0.6

_YEAR_RE = re.compile(r"\d{4}")


def _load() -> dict | None:
    global _table

    if _table is not None:
        return _table

    try:
        _table = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _table = None

    return _table


def church_table() -> dict | None:
    return _load()


def style_for_label(label: str) -> str | None:
    """Подпись детектора → ключ стиля храма."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold().replace("_", " ")

    return table.get("labels", {}).get(key)


def _parse_year(value) -> int | None:
    """start_date («1893», «1893-05-12», «1780/1790») → год."""

    match = _YEAR_RE.search(str(value or ""))

    if not match:
        return None

    year = int(match.group(0))

    return year if 1000 <= year <= 2100 else None


def _overpass_churches(lat: float, lon: float, radius_m: int) -> list[dict]:
    """Запросить amenity=place_of_worship вокруг точки.

    Возвращает список {"lat", "lon", "tags"}; у ways координаты
    берутся из center (out center tags).
    """

    query = (
        "[out:json][timeout:{timeout}];\n"
        "(\n"
        "  node(around:{radius},{lat},{lon})[amenity=place_of_worship];\n"
        "  way(around:{radius},{lat},{lon})[amenity=place_of_worship];\n"
        ");\n"
        "out center tags;\n"
    ).format(lat=lat, lon=lon, radius=radius_m, timeout=OVERPASS_TIMEOUT)

    try:
        payload = request_json(
            MAP_SEARCH_OVERPASS_URLS,
            method="GET",
            params={"data": query},
            timeout=OVERPASS_TIMEOUT,
            attempts=2,
            backoff=1.0,
        )
    except HttpError:
        return []

    churches: list[dict] = []

    for el in payload.get("elements") or []:
        if not isinstance(el, dict):
            continue

        tags = el.get("tags") or {}
        lat_item = el.get("lat")
        lon_item = el.get("lon")

        if lat_item is None and el.get("center"):
            lat_item = el["center"].get("lat")
            lon_item = el["center"].get("lon")

        if lat_item is None or lon_item is None:
            continue

        churches.append({"lat": float(lat_item), "lon": float(lon_item), "tags": tags})

    return churches


def _style_by_year(year: int) -> tuple[str, dict] | None:
    """Год постройки → самый узкий стиль, чья эпоха его накрывает."""

    table = _load()

    if not table:
        return None

    best = None

    for key, data in (table.get("styles") or {}).items():
        era = data.get("era") or []

        if len(era) == 2 and era[0] <= year <= era[1]:
            width = era[1] - era[0]

            if best is None or width < best[0]:
                best = (width, key, data)

    return (best[1], best[2]) if best else None


def churches_zone(
    labels=None,
    center=None,
    created_at=None,
    nearby=None,
) -> dict | None:
    """Point-зона храма: стиль из кадра, подтверждение датировкой OSM.

    labels — подписи детектора (вид храма), center — (lat, lon)
    лучшего кандидата/априора, nearby — результат _overpass_churches
    (можно не передавать: тогда только визуальный стиль).
    """

    table = _load()

    if not table:
        return None

    styles = table.get("styles") or {}

    if isinstance(created_at, str):
        try:
            created_at = date.fromisoformat(created_at[:10])
        except ValueError:
            created_at = None

    nearby = [c for c in (nearby or []) if isinstance(c, dict)]

    # 1. Стиль из визуальных меток.
    style_key = None
    style_data = None

    for label in labels or []:
        key = style_for_label(label)

        if key and key in styles:
            style_key, style_data = key, styles[key]
            break

    # 2. Стиль из датировки OSM (если в кадре храм есть, но не опознан).
    dated = None

    for church in nearby:
        year = _parse_year((church.get("tags") or {}).get("start_date"))

        if year is not None:
            dated = (church, year)
            break

    if style_data is None and dated is not None:
        found = _style_by_year(dated[1])

        if found:
            style_key, style_data = found

    # Без опознанного стиля и без датированного храма канала нет.
    if style_data is None and not nearby:
        return None

    era = list(style_data.get("era") or []) if style_data else []
    confidence = float(style_data.get("confidence") or 0.35) if style_data else 0.35

    # 3. Точка: датированный/первый храм OSM, иначе центр кандидата.
    lat = lon = None
    point_source = "center"

    if dated is not None:
        lat, lon = dated[0]["lat"], dated[0]["lon"]
        point_source = "overpass"
    elif nearby:
        lat, lon = nearby[0]["lat"], nearby[0]["lon"]
        point_source = "overpass"
    elif center is not None:
        try:
            lat, lon = float(center[0]), float(center[1])
        except (TypeError, ValueError, IndexError):
            lat = lon = None

    if lat is None or lon is None:
        # Без координат point не заводится; канал молчит.
        return None

    # 4. Подтверждение стиля датировкой: +уверенность, но не выше 0.6.
    confirmed = False
    conflict = False

    if style_data is not None and dated is not None and len(era) == 2:
        if era[0] <= dated[1] <= era[1]:
            confirmed = True
            confidence += 0.1
        else:
            # Храм рядом построен вне эпохи стиля: метка сомнительна.
            confidence -= 0.1

    # Видимость стиля во времени: золотые главы — только после
    # реставрации, руина без куполов — только после 1930-х.
    visible_from = (style_data or {}).get("visible_from")

    if visible_from and created_at is not None and created_at.year < int(visible_from):
        conflict = True
        confidence = 0.0

    confidence = max(0.0, min(MAX_CONFIDENCE, confidence))

    label_ru = style_data["label_ru"] if style_data else "Дом молитвы"
    era_text = f"{era[0]}–{era[1]}" if len(era) == 2 else "эпоха не определена"

    sources = f"church_styles:{style_key or 'osm_only'}"

    if point_source == "overpass":
        sources += "+overpass:place_of_worship"

    if conflict:
        return {
            "kind": "point",
            "geometry": {"lat": lat, "lon": lon, "radius_km": 2.0},
            "time_window": None,
            "confidence": 0.0,
            "source_table": sources,
            "hard": False,
            "label": f"Храм: {label_ru} — анахронизм стиля и даты",
            "implies": {
                "era": era,
                "notes": (
                    f"стиль «{label_ru}» не мог выглядеть так до "
                    f"{visible_from} года"
                ),
            },
            "conflict": True,
        }

    notes = f"постройка {era_text}"

    if confirmed:
        notes += ", датировка OSM подтверждает стиль"
    elif dated is not None and len(era) == 2:
        notes += f"; ближайший датированный храм {dated[1]} г."

    return {
        "kind": "point",
        "geometry": {"lat": lat, "lon": lon, "radius_km": 2.0},
        "time_window": None,
        "confidence": round(confidence, 2),
        "source_table": sources,
        "hard": False,
        "label": f"Храм: {label_ru} ({era_text})",
        "implies": {
            "lat": lat,
            "lon": lon,
            "era": era,
            "region": [lat - 0.05, lat + 0.05],
            "notes": notes,
        },
    }


__all__ = [
    "church_table",
    "style_for_label",
    "churches_zone",
    "_overpass_churches",
]
