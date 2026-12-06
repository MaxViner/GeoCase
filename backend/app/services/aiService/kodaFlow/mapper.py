"""Маппинг ответа потока в поля ввода map_localization.

Ответ потока (см. prompt.SCHEMA) превращается в ``overrides`` для
``recount.recompute`` — тот же формат, что присылает форма карты.
Поля названы идентично, поэтому ручная правка и автозаполнение из
потока смешиваются без конфликта.

Правила маппинга:
- гипотеза с координатами → кандидат (place_queries с lat/lon),
  точка на карте появится сразу, без геокодера;
- гипотеза без координат → строка поиска (геокодируется стадией);
- validation="unverified": поток не сверялся со справочником,
  стадия понизит вес таких точек — это честно и ожидаемо;
- некорректные числа и координаты отбрасываются, а не падают.
"""

from __future__ import annotations

from app.config import PLACE_RADIUS_DEFAULT_KM, PLACE_PRECISION_RADIUS_KM
from app.services.mapLocalizationService.geo_utils import (
    bbox_from_point,
    latitude_band,
    number,
)
from app.services.aiService.kodaFlow.prompt import (
    LANDSCAPE_CHOICES,
    PRECISION_CHOICES,
)


# Границы правдоподобия: вне их координата считается выдумкой.
LAT_LIMIT = 90.0
LON_LIMIT = 180.0

MAX_HYPOTHESES = 6
MAX_PLACE_QUERIES = 12
MAX_ROAD_POSTS = 8
MAX_EXCLUDE_AREAS = 6

# Кандидат из потока не может быть «подтверждён справочником».
VALIDATION = "unverified"

# Насколько поток понижает вес неподтверждённой точки: стадия
# делает то же самое для unverified (см. candidates._from_places).
UNVERIFIED_CAP = 0.4


def map_answer(answer: dict) -> dict:
    """Собрать overrides и человекочитаемые гипотезы из ответа."""

    if not isinstance(answer, dict):
        raise ValueError("Ответ потока не является JSON-объектом.")

    notes: list[str] = []

    hypotheses = _hypotheses(answer.get("hypotheses"), notes)
    overrides: dict = {}

    places = _place_queries(
        answer.get("place_queries"),
        hypotheses,
        notes,
    )

    if places:
        overrides["place_queries"] = places

    region = _region_query(answer.get("region_query"), hypotheses)

    if region:
        overrides["region_query"] = region

    posts = _road_posts(answer.get("road_posts"), notes)

    if posts:
        overrides["road_posts"] = posts

    band = latitude_band(answer.get("latitude_band"))

    if band:
        overrides["latitude_band"] = band

    window = _date_window(answer.get("date_window"))

    if window:
        overrides["date_window"] = window

    country = _country(answer.get("country"))

    if country:
        overrides["country"] = country

    landscape = _landscape(answer.get("landscape"), notes)

    if landscape:
        overrides["landscape"] = landscape

    areas = _exclude_areas(answer.get("exclude_areas"), notes)

    if areas:
        overrides["exclude_areas"] = areas

    center = _center(hypotheses)

    if center:
        overrides["center"] = center

    return {
        "overrides": overrides,
        "hypotheses": hypotheses,
        "notes": notes,
        "summary": str(answer.get("summary") or "").strip()[:1200],
        "search_queries": _strings(
            answer.get("search_queries"),
            limit=10,
            max_len=200,
        ),
        "conflicts": _strings(
            answer.get("conflicts"),
            limit=MAX_HYPOTHESES,
            max_len=300,
        ),
        "confidence_note": str(answer.get("confidence_note") or "")[:600],
    }


# ─────────────────────── гипотезы ───────────────────────


def _hypotheses(value, notes: list) -> list[dict]:
    items = value if isinstance(value, list) else []
    result = []

    if not items:
        notes.append("Поток не вернул ни одной гипотезы.")

    for index, raw in enumerate(items[:MAX_HYPOTHESES], start=1):
        if not isinstance(raw, dict):
            continue

        label = " ".join(str(raw.get("label") or "").split())[:160]

        if not label:
            continue

        latitude = _coordinate(raw.get("lat"), LAT_LIMIT)
        longitude = _coordinate(raw.get("lon"), LON_LIMIT)

        if (latitude is None) != (longitude is None):
            notes.append(
                f"Гипотеза «{label[:40]}»: координата неполная "
                "(lat/lon), точка не построена."
            )
            latitude = longitude = None

        confidence = _confidence(raw.get("confidence"))
        precision = _precision(raw.get("precision"))
        radius = _radius(raw.get("radius_km"), precision)

        hypothesis = {
            "id": f"K{index}",
            "label": label,
            "lat": latitude,
            "lon": longitude,
            "radius_km": radius,
            "bbox": (
                bbox_from_point(latitude, longitude, radius)
                if latitude is not None and longitude is not None
                else None
            ),
            "precision": precision,
            "confidence": confidence,
            "group": _group(raw.get("group")),
            "reason": " ".join(str(raw.get("reason") or "").split())[:400],
            "next_check": " ".join(
                str(raw.get("next_check") or "").split()
            )[:300],
            "sources": ["koda_flow"],
            "validation": VALIDATION,
        }

        result.append(hypothesis)

    if items and not result:
        notes.append("Все гипотезы потока отброшены: нет читаемых меток.")

    return result


# ─────────────────── поля ввода (overrides) ───────────────────


def _place_queries(value, hypotheses: list, notes: list) -> list[dict]:
    """Строки поиска из ответа + координатные гипотезы как точки."""

    places: list[dict] = []
    seen: set[str] = set()

    for raw in value if isinstance(value, list) else []:
        if isinstance(raw, str):
            raw = {"text": raw}

        if not isinstance(raw, dict):
            continue

        text = " ".join(str(raw.get("text") or "").split())

        if len(text) < 4 or text.casefold() in seen:
            continue

        seen.add(text.casefold())
        places.append({
            "text": text[:160],
            "kind": str(raw.get("kind") or "place_mention")[:32],
            "lat": None,
            "lon": None,
            "precision": "",
            "display_name": "",
            "validation": VALIDATION,
            "confidence": 0.4,
            "cluster_id": None,
            "timestamp": None,
        })

    # Гипотеза с координатами — готовая точка: стадия построит
    # кандидата без геокодера.
    for hypothesis in hypotheses:
        if hypothesis["lat"] is None or hypothesis["lon"] is None:
            continue

        text = hypothesis["label"]

        if text.casefold() in seen:
            continue

        if len(places) >= MAX_PLACE_QUERIES:
            notes.append(
                "Список топонимов обрезан по лимиту поля ввода."
            )
            break

        seen.add(text.casefold())
        places.append({
            "text": text[:160],
            "kind": "place_mention",
            "lat": hypothesis["lat"],
            "lon": hypothesis["lon"],
            "precision": hypothesis["precision"],
            "display_name": hypothesis["reason"][:240],
            "validation": VALIDATION,
            "confidence": hypothesis["confidence"],
            "cluster_id": None,
            "timestamp": None,
        })

    return places[:MAX_PLACE_QUERIES]


def _region_query(value, hypotheses: list) -> dict | None:
    if isinstance(value, dict):
        text = " ".join(str(value.get("text") or "").split())
        latitude = _coordinate(value.get("lat"), LAT_LIMIT)
        longitude = _coordinate(value.get("lon"), LON_LIMIT)

        if not text:
            return None

        return {
            "text": text[:160],
            "lat": latitude,
            "lon": longitude,
            "precision": _precision(value.get("precision")),
            "confidence": _confidence(value.get("confidence")),
        }

    text = " ".join(str(value or "").split())

    if not text:
        # Подсказка: регион может быть указан административной
        # гипотезой (group="admin").
        for hypothesis in hypotheses:
            if hypothesis["group"] == "admin":
                text = hypothesis["label"]
                break

    if not text:
        return None

    return {
        "text": text[:160],
        "lat": None,
        "lon": None,
        "precision": "region",
        "confidence": 0.5,
    }


def _road_posts(value, notes: list) -> list[dict]:
    posts = []

    for raw in value if isinstance(value, list) else []:
        if isinstance(raw, str):
            raw = _parse_post(raw)

        if not isinstance(raw, dict):
            continue

        road_ref = " ".join(str(raw.get("road_ref") or "").split())[:32]
        km = number(raw.get("km"))

        if not road_ref and km is None:
            continue

        if km is not None and not (0 <= km <= 10000):
            notes.append(f"Км-столб {road_ref}: значение {km} вне диапазона.")
            km = None

        posts.append({
            "road_ref": road_ref or None,
            "km": km,
            "raw": (
                f"{road_ref}, {km:g} км"
                if road_ref and km is not None
                else (road_ref or f"{km:g} км")
            )[:120],
            "confidence": _confidence(raw.get("confidence"), 0.5),
            "timestamp": None,
            "artifact": None,
            "matched": False,
            "lat": _coordinate(raw.get("lat"), LAT_LIMIT),
            "lon": _coordinate(raw.get("lon"), LON_LIMIT),
            "origin": "koda_flow",
        })

    return posts[:MAX_ROAD_POSTS]


def _center(hypotheses: list) -> dict | None:
    """Опорная точка: сильнейшая координатная гипотеза."""

    points = [
        item
        for item in hypotheses
        if item["lat"] is not None and item["lon"] is not None
    ]

    if not points:
        return None

    best = max(points, key=lambda item: item["confidence"])

    return {
        "lat": best["lat"],
        "lon": best["lon"],
        "radius_km": best["radius_km"] or 5.0,
    }


def _date_window(value) -> list[str] | None:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None

    start = _iso_date(value[0])
    end = _iso_date(value[1])

    if not start or not end:
        return None

    return [min(start, end), max(start, end)]


def _country(value) -> dict | None:
    if isinstance(value, dict):
        code = str(value.get("code") or "").strip().upper()
        name = str(value.get("name") or code).strip()
    else:
        code = str(value or "").strip().upper()
        name = code

    if not code:
        return None

    return {
        "code": code[:8],
        "name": name[:64],
        "score": _confidence(value.get("score"), 0.6) if isinstance(value, dict) else 0.6,
        "signals": ["поток Koda"],
    }


def _landscape(value, notes: list) -> list[str]:
    tags = []

    for raw in value if isinstance(value, list) else []:
        tag = str(raw or "").strip().casefold()[:32]

        if not tag:
            continue

        if tag not in LANDSCAPE_CHOICES:
            notes.append(f"Ландшафт «{tag}» не из справочника — пропущен.")
            continue

        if tag not in tags:
            tags.append(tag)

    return tags[:6]


def _exclude_areas(value, notes: list) -> list[list[float]]:
    areas = []

    for raw in value if isinstance(value, list) else []:
        if not isinstance(raw, (list, tuple)) or len(raw) < 4:
            continue

        values = [number(item) for item in raw[:4]]

        if any(item is None for item in values):
            continue

        west, south, east, north = values

        if west > east:
            west, east = east, west

        if south > north:
            south, north = north, south

        if not (-90 <= south <= 90 and -90 <= north <= 90):
            notes.append("Исключаемая область вне широт — отброшена.")
            continue

        areas.append([
            round(west, 6),
            round(max(south, -85.0), 6),
            round(east, 6),
            round(min(north, 85.0), 6),
        ])

    return areas[:MAX_EXCLUDE_AREAS]


# ─────────────────────── нормализаторы ───────────────────────


def _coordinate(value, limit: float) -> float | None:
    result = number(value)

    if result is None or abs(result) > limit:
        return None

    return round(result, 6)


def _confidence(value, default: float = 0.4) -> float:
    result = number(value)

    if result is None:
        return default

    return round(max(0.05, min(0.99, result)), 3)


def _precision(value) -> str:
    key = str(value or "").casefold().strip()

    return key if key in PRECISION_CHOICES else ""


def _radius(value, precision: str) -> float:
    """Радиус: явное значение или типовое для точности."""

    result = number(value)

    if result is not None and 0.05 <= result <= 2000.0:
        return round(result, 3)

    if precision:
        return PLACE_PRECISION_RADIUS_KM.get(precision, PLACE_RADIUS_DEFAULT_KM)

    return PLACE_RADIUS_DEFAULT_KM


def _group(value) -> str:
    key = str(value or "").casefold().strip()
    allowed = {
        "geo", "infra", "toponym", "admin", "season",
        "flora", "fauna", "landscape", "text",
    }

    return key if key in allowed else "toponym"


def _strings(value, limit: int, max_len: int) -> list[str]:
    result = []

    for raw in value if isinstance(value, list) else []:
        text = " ".join(str(raw or "").split())[:max_len]

        if text:
            result.append(text)

    return result[:limit]


def _iso_date(value) -> str:
    text = str(value or "").strip()

    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]

    return ""


_POST_RE = None


def _parse_post(text: str) -> dict:
    """Разобрать строку вида «Р-132 45 км» (как inputs._parse_post_text)."""

    import re

    global _POST_RE

    if _POST_RE is None:
        _POST_RE = re.compile(
            r"([12]?\s?[АМР]\s?-?\s?\d{1,3})",
            re.IGNORECASE,
        )

    raw = " ".join(str(text or "").split())
    road_ref = None
    match = _POST_RE.search(raw)

    if match:
        road_ref = re.sub(r"\s+", "", match.group(1)).upper()
        road_ref = re.sub(r"([АМР])(\d)", r"\1-\2", road_ref)

    remainder = raw[match.end():] if match else raw
    km = None
    km_match = re.search(r"(\d{1,3}(?:[.,]\d{1,3})?)\s*(?:км|km)?", remainder, re.IGNORECASE)

    if km_match:
        km = number(km_match.group(1).replace(",", "."))

    return {"road_ref": road_ref, "km": km, "raw": raw[:120]}


__all__ = ["map_answer"]
