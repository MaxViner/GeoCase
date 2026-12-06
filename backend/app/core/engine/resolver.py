"""Резолвер гипотез в координаты (ТЗ 2.1.2).

Движок гипотез остаётся чистой функцией над досье: он не ходит в
сеть и не знает про карты. Резолвер — отдельный слой, который берёт
готовую гипотезу и пытается превратить её полосу в точки-кандидаты:

    R6 (coordinates)  — точки уже в geometry.points;
    R2 (place_name)   — подтверждённые координаты или Nominatim;
    R1 (km_post)      — точка км-столба из улики или центр дороги OSM;
    R3/R4/R7          — населённые пункты в полосе из OSM-дампа.

Если точек нет, гипотеза остаётся полосой, но ``next_check``
становится конкретным действием: ссылкой на карту, а не «найти на
карте». Сеть включается явно (``use_network=True``), чтобы юнит-тесты
и ранние чекпоинты не ждали Overpass/Nominatim.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from app.config import DATA_DIR, MAP_SEARCH_OVERPASS_URLS


PLACE_CACHE = Path(
    DATA_DIR / "ghost_map" / "osm_places_tver.json"
)
MAX_CANDIDATES = 8
MAX_PLACES = 5

_URLS = {
    "yandex": "https://yandex.ru/maps/?ll={lon:.6f},{lat:.6f}&pt={lon:.6f},{lat:.6f}&z=12",
    "osm": "https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=13/{lat:.6f}/{lon:.6f}",
    "google": "https://www.google.com/maps/@{lat:.6f},{lon:.6f},12z",
}

_PLACES: list[dict] | None = None


def _number(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default

    return number if math.isfinite(number) else default


def _bbox(hypothesis: dict) -> dict | None:
    """Нормализованный bbox гипотезы: geometry.bbox или region."""

    geometry = hypothesis.get("geometry") or {}
    bbox = geometry.get("bbox") or hypothesis.get("bbox")

    if isinstance(bbox, dict):
        lat_min = _number(bbox.get("lat_min"))
        lat_max = _number(bbox.get("lat_max"))
        lon_min = _number(bbox.get("lon_min"))
        lon_max = _number(bbox.get("lon_max"))

        if lat_min is not None and lat_max is not None:
            return {
                "lat_min": min(lat_min, lat_max),
                "lat_max": max(lat_min, lat_max),
                "lon_min": lon_min,
                "lon_max": lon_max,
            }

    region = geometry.get("region") or hypothesis.get("region")

    if isinstance(region, dict):
        return _bbox({"bbox": region})

    if isinstance(region, (list, tuple)) and len(region) >= 2:
        lat_min = _number(region[0])
        lat_max = _number(region[1])

        if lat_min is None or lat_max is None:
            return None

        return {
            "lat_min": min(lat_min, lat_max),
            "lat_max": max(lat_min, lat_max),
            "lon_min": None,
            "lon_max": None,
        }

    return None


def _inside(lat: float, lon: float | None, bbox: dict | None) -> bool:
    if not bbox:
        return True

    if not (bbox["lat_min"] - 1e-9 <= lat <= bbox["lat_max"] + 1e-9):
        return False

    if lon is None or bbox.get("lon_min") is None:
        return True

    return bbox["lon_min"] - 1e-9 <= lon <= bbox["lon_max"] + 1e-9


def _candidate(
    lat,
    lon,
    *,
    source: str,
    score: float,
    label: str = "",
    **extra,
) -> dict | None:
    lat = _number(lat)
    lon = _number(lon)

    if lat is None or lon is None:
        return None

    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None

    return {
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "source": source,
        "score": round(max(0.01, min(0.99, score)), 3),
        "label": str(label or source)[:160],
        "url": _URLS["yandex"].format(lat=lat, lon=lon),
        **extra,
    }


def map_links(lat: float, lon: float) -> list[dict]:
    """Ссылки на карты для точки-кандидата (ТЗ 2.2.2)."""

    return [
        {
            "provider": provider,
            "url": template.format(lat=lat, lon=lon),
        }
        for provider, template in _URLS.items()
    ]


def _region_link(bbox: dict | None) -> str | None:
    if not bbox:
        return None

    lat = (bbox["lat_min"] + bbox["lat_max"]) / 2
    lon_min = bbox.get("lon_min")
    lon_max = bbox.get("lon_max")

    if lon_min is None or lon_max is None:
        return (
            "https://yandex.ru/maps/?ll=35.0,{lat:.6f}&z=7"
            .format(lat=lat)
        )

    lon = (lon_min + lon_max) / 2

    return f"https://yandex.ru/maps/?ll={lon:.6f},{lat:.6f}&z=7"


def _dedupe(candidates: list[dict]) -> list[dict]:
    result = []
    seen = set()

    for item in sorted(
        candidates,
        key=lambda value: -_number(value.get("score"), 0.0),
    ):
        key = (
            round(_number(item.get("lat"), 0.0), 4),
            round(_number(item.get("lon"), 0.0), 4),
        )

        if key in seen:
            continue

        seen.add(key)
        result.append(item)

        if len(result) >= MAX_CANDIDATES:
            break

    return result


def _points(hypothesis: dict) -> list[dict]:
    geometry = hypothesis.get("geometry") or {}
    result = []

    for point in geometry.get("points") or []:
        if not isinstance(point, dict):
            continue

        source = str(point.get("source") or "coordinates")
        score = 0.9 if source in ("place_name", "coordinates") else 0.85
        item = _candidate(
            point.get("lat"),
            point.get("lon"),
            source=source,
            score=score,
            label=hypothesis.get("statement") or source,
        )

        if item:
            result.append(item)

    return result


def _places_in_band(hypothesis: dict, context: dict | None) -> list[dict]:
    """Населённые пункты в полосе из локального OSM-дампа."""

    context = context or {}
    provided = context.get("places")

    if isinstance(provided, list):
        elements = provided
    else:
        elements = _load_places()

    bbox = _bbox(hypothesis)
    result = []

    for element in elements or []:
        if not isinstance(element, dict):
            continue

        center = element.get("center") or {}
        lat = _number(
            element.get("lat"),
            _number(center.get("lat")),
        )
        lon = _number(
            element.get("lon"),
            _number(center.get("lon")),
        )

        if lat is None or not _inside(lat, lon, bbox):
            continue

        tags = element.get("tags") or {}
        place = str(tags.get("place") or "locality")
        name = str(tags.get("name") or tags.get("name:ru") or "населённый пункт")
        score = {
            "town": 0.58,
            "village": 0.54,
            "hamlet": 0.5,
        }.get(place, 0.45)

        item = _candidate(
            lat,
            lon,
            source="osm_places",
            score=score,
            label=f"{name} ({place})",
            place=place,
        )

        if item:
            result.append(item)

        if len(result) >= MAX_PLACES:
            break

    return result


def _load_places() -> list[dict]:
    global _PLACES

    if _PLACES is not None:
        return _PLACES

    try:
        payload = json.loads(PLACE_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _PLACES = []
        return _PLACES

    elements = payload.get("elements") if isinstance(payload, dict) else payload
    _PLACES = [item for item in elements or [] if isinstance(item, dict)]
    return _PLACES


def _resolve_place_name(
    hypothesis: dict,
    *,
    use_network: bool,
    validator=None,
) -> list[dict]:
    details = hypothesis.get("details") or {}
    implies = hypothesis.get("implies") or {}
    text = str(implies.get("text") or hypothesis.get("source_observed") or "")

    lat = _number(details.get("latitude"))
    lon = _number(details.get("longitude"))

    if details.get("validation") == "confirmed" and lat is not None:
        item = _candidate(
            lat,
            lon,
            source="place_name",
            score=0.9,
            label=text or "топоним",
        )
        return [item] if item else []

    if not use_network or not text:
        return []

    try:
        if validator is None:
            from app.services.geoInspectorService.place_validation import (
                NominatimValidator,
            )

            validator = NominatimValidator()

        result = validator.validate(text)
    except Exception:
        return []

    if result.get("status") != "confirmed":
        return []

    item = _candidate(
        result.get("lat"),
        result.get("lon"),
        source="nominatim",
        score=0.88,
        label=text,
        precision=result.get("precision"),
        display_name=result.get("display_name"),
    )

    return [item] if item else []


def _resolve_km_post(
    hypothesis: dict,
    *,
    use_network: bool,
) -> list[dict]:
    implies = hypothesis.get("implies") or {}
    road_ref = str(implies.get("road_ref") or "").strip()

    if not use_network or not road_ref:
        return []

    try:
        from app.services.mapLocalizationService.geocode import _search_overpass

        sink: dict = {}
        road = _search_overpass(road_ref, sink)
    except Exception:
        return []

    if not road or road.get("lat") is None:
        return []

    km = implies.get("km")
    label = f"{road_ref}, {km:g} км" if isinstance(km, (int, float)) else road_ref
    item = _candidate(
        road.get("lat"),
        road.get("lon"),
        source="overpass_road",
        score=0.55,
        label=label,
        road_ref=road_ref,
        km=km,
    )

    return [item] if item else []


def resolve(
    hypothesis: dict,
    context: dict | None = None,
    *,
    use_network: bool = False,
    validator=None,
) -> list[dict]:
    """Вернуть точки-кандидаты для одной гипотезы."""

    if not isinstance(hypothesis, dict):
        return []

    rule_id = str(hypothesis.get("rule_id") or "")
    candidates = _points(hypothesis)

    if rule_id == "R2":
        candidates.extend(
            _resolve_place_name(
                hypothesis,
                use_network=use_network,
                validator=validator,
            )
        )

    elif rule_id == "R1":
        candidates.extend(
            _resolve_km_post(hypothesis, use_network=use_network)
        )

    elif rule_id in ("R3", "R4", "R7"):
        candidates.extend(_places_in_band(hypothesis, context))

    return _dedupe(candidates)


def annotate(
    hypotheses: list[dict],
    context: dict | None = None,
    *,
    use_network: bool = False,
    validator=None,
) -> list[dict]:
    """Дополнить гипотезы кандидатами, ссылками и конкретной проверкой."""

    for hypothesis in hypotheses or []:
        if not isinstance(hypothesis, dict):
            continue

        candidates = resolve(
            hypothesis,
            context,
            use_network=use_network,
            validator=validator,
        )
        hypothesis["candidates"] = candidates
        hypothesis["candidate_count"] = len(candidates)

        if candidates:
            hypothesis["band_label"] = (
                f"полоса сужена до {len(candidates)} точек"
            )
            hypothesis["map_query"] = _candidate_query(candidates[0])
            hypothesis["search_queries"] = [
                {
                    "text": item.get("label") or "точка",
                    "lat": item["lat"],
                    "lon": item["lon"],
                    "links": map_links(item["lat"], item["lon"]),
                }
                for item in candidates[:3]
            ]
            hypothesis["next_check"] = (
                f"открыть {candidates[0]['url']} и сверить точку "
                "с кадром и соседними уликами"
            )
        else:
            link = _region_link(_bbox(hypothesis))
            hypothesis["search_queries"] = []

            if link:
                hypothesis["map_query"] = {
                    "provider": "yandex",
                    "url": link,
                }
                hypothesis["next_check"] = (
                    f"открыть {link} и сузить область по км-столбам, "
                    "топонимам или GPS"
                )

    return hypotheses


def enrich_result(
    result: dict,
    context: dict | None = None,
    *,
    use_network: bool = False,
    validator=None,
) -> dict:
    """Применить резолвер к результату ``engine.run``/``evaluate``."""

    hypotheses = result.get("hypotheses") or []
    annotate(
        hypotheses,
        context,
        use_network=use_network,
        validator=validator,
    )

    result["resolved_candidates"] = sum(
        len(item.get("candidates") or []) for item in hypotheses
    )

    return result


def _candidate_query(candidate: dict) -> dict:
    return {
        "provider": "yandex",
        "url": candidate["url"],
        "lat": candidate["lat"],
        "lon": candidate["lon"],
        "text": candidate.get("label") or "",
    }


__all__ = [
    "annotate",
    "enrich_result",
    "map_links",
    "resolve",
    "MAX_CANDIDATES",
]
