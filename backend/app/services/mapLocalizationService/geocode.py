"""Сетевой геокод: Nominatim + Overpass для км-столбов.

Переиспользует NominatimValidator из place_validation (кэш, лимиты,
предохранитель). Для км-столбов — Overpass: ищет highway по номеру
дороги и возвращает центральный bbox.

Модуль никогда не падает: ошибка сети → деградация с note.
"""

from __future__ import annotations

import json
import math
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.config import (
    KM_POST_MATCH_RADIUS_KM,
    MAP_SEARCH_MAX_GEOCODING,
    MAP_SEARCH_MAX_OVERPASS,
    MAP_SEARCH_NETWORK_TIMEOUT,
    MAP_SEARCH_OVERPASS_URLS,
    KM_POST_MATCH_LIMIT,
    KM_POST_ALONG_TOLERANCE_KM,
)
from app.services.geoInspectorService.place_validation import (
    NominatimValidator,
)
from app.services.mapLocalizationService.geo_utils import (
    bbox_from_point,
    bbox_of,
    center_of,
    deg_lat_to_km,
    intersect,
    km_to_deg_lat,
    km_to_deg_lon,
    number,
)


def geocode(
    values: dict,
    validator: NominatimValidator | None = None,
    use_network: bool = True,
) -> dict:
    """Выполнить сетевой геокод: топонимы, регион, км-столбы.

    Возвращает:
    - geocoded_places — список с lat/lon (если были и нужны).
    - geocoded_region — bbox региона.
    - km_post_matches — точки на дорогах.
    - degradations — список причин недоступности сети.
    """

    values = values if isinstance(values, dict) else {}
    use_network = bool(values.get("use_network")) if "use_network" in values else use_network

    validator = validator or NominatimValidator()
    degradations = []

    result = {
        "geocoded_places": [],
        "geocoded_region": None,
        "km_post_matches": [],
        "degradations": [],
    }

    if not use_network:
        result["degradations"].append(
            "Сетевой поиск отключён: точки не будут добавлены."
        )
        return result

    # 1. Топонимы/адреса без координат → Nominatim.
    places = _geocode_places(values, validator, result)
    result["geocoded_places"] = places

    # 2. Регион → Nominatim.
    region = _geocode_region(values, validator, result)
    result["geocoded_region"] = region

    # 3. Км-столбы → Overpass (дороги).
    km_matches = _geocode_km_posts(values, result)
    result["km_post_matches"] = km_matches

    if validator.unavailable or validator.skipped:
        result["degradations"].append(
            "Nominatim недоступен или исчерпан лимит: "
            "не проверено улик — "
            f"{validator.unavailable + validator.skipped}."
        )

    return result


# ─────────────────────── Nominatim ───────────────────────


def _geocode_places(values: dict, validator, result: dict) -> list[dict]:
    places = values.get("place_queries") or []
    geocoded = []

    for item in places:
        if not isinstance(item, dict):
            continue

        lat = number(item.get("lat"))
        lon = number(item.get("lon"))

        if lat is not None and lon is not None:
            geocoded.append({
                **item,
                "geocoded": True,
                "method": "already_geocoded",
            })
            continue

        text = " ".join(str(item.get("text") or "").split())

        if len(text) < 4:
            continue

        if validator.lookups >= MAP_SEARCH_MAX_GEOCODING:
            geocoded.append({
                **item,
                "geocoded": False,
                "method": "rate_limited",
            })
            continue

        validation = validator.validate(text)

        if validation.get("status") == "confirmed":
            geocoded.append({
                **item,
                "lat": validation.get("lat"),
                "lon": validation.get("lon"),
                "precision": validation.get("precision"),
                "display_name": validation.get("display_name"),
                "validation": "confirmed",
                "geocoded": True,
                "method": "nominatim",
            })
        elif validation.get("status") == "unavailable":
            geocoded.append({
                **item,
                "geocoded": False,
                "method": "nominatim_unavailable",
            })

    return geocoded[:12]


def _geocode_region(values: dict, validator, result: dict) -> list[float] | None:
    region = values.get("region_query")

    if not isinstance(region, dict):
        return None

    lat = number(region.get("lat"))
    lon = number(region.get("lon"))

    if lat is not None and lon is not None:
        return bbox_from_point(lat, lon, 30.0)

    text = " ".join(str(region.get("text") or "").split())

    if not text or len(text) < 4:
        return None

    validation = validator.validate(text)

    if validation.get("status") != "confirmed":
        return None

    latitude = validation.get("lat")
    longitude = validation.get("lon")

    if latitude is None or longitude is None:
        return None

    return bbox_from_point(latitude, longitude, 30.0)


# ─────────────────────── Overpass км-столбы ───────────────────────


def _geocode_km_posts(values: dict, result: dict) -> list[dict]:
    """Найти точки на дорогах по номерам km-столбов."""

    posts = values.get("road_posts") or []
    posts = [
        p for p in posts
        if isinstance(p, dict) and (p.get("road_ref") or p.get("km") is not None)
    ]

    matches = []
    seen_roads: dict[str, dict] = {}

    for post in posts[:KM_POST_MATCH_LIMIT]:
        road_ref = str(post.get("road_ref") or "").strip()

        if not road_ref:
            continue

        if road_ref in seen_roads:
            _merge_km(seen_roads[road_ref], post)
            continue

        road = _search_overpass(road_ref, result)

        if road:
            seen_roads[road_ref] = road

        _merge_km(road, post)

        if road:
            matches.append(road)

    return [
        item for item in matches
        if item.get("matched") and item.get("lat") is not None
    ]


def _search_overpass(road_ref: str, result: dict) -> dict:
    """Overpass: highway с ref = road_ref, out center."""

    query = (
        '[out:json][timeout:15];'
        f'way["ref"="{road_ref}"]["highway"];'
        'out center;'
    )

    payload = _overpass_request(query, result)

    if not isinstance(payload, dict):
        return _empty_road(road_ref)

    elements = [
        item for item in payload.get("elements") or []
        if isinstance(item, dict) and item.get("type") == "way"
    ]

    if not elements:
        return _empty_road(road_ref)

    center = elements[0].get("center")

    if not isinstance(center, dict):
        return _empty_road(road_ref)

    try:
        lat = float(center.get("lat"))
        lon = float(center.get("lon"))
    except (TypeError, ValueError):
        return _empty_road(road_ref)

    return {
        "road_ref": road_ref,
        "lat": lat,
        "lon": lon,
        "bbox": bbox_from_point(lat, lon, KM_POST_MATCH_RADIUS_KM),
        "matched": False,  # точный км пока не интерполирован
        "km": None,
        "method": "overpass_center",
        "way_count": len(elements),
        "degraded": True,
    }


def _merge_km(road: dict, post: dict) -> None:
    """Добавить км-отметку к найденной дороге."""

    if not isinstance(road, dict) or not isinstance(post, dict):
        return

    km = number(post.get("km"))

    if km is None:
        return

    if "kms" not in road:
        road["kms"] = []

    if km not in road["kms"]:
        road["kms"].append(km)

    # Совпавшим считаем только столб с реальной точкой на карте:
    # иначе кандидат с lat=None попадёт в список как «найденный».
    road["matched"] = bool(
        road.get("lat") is not None and road.get("lon") is not None
    )
    road["km"] = km


def _empty_road(road_ref: str) -> dict:
    return {
        "road_ref": road_ref,
        "lat": None,
        "lon": None,
        "bbox": None,
        "matched": False,
        "km": None,
        "method": "not_found",
        "way_count": 0,
        "degraded": True,
    }


def _overpass_request(query: str, result: dict) -> dict:
    errors = []

    for url in MAP_SEARCH_OVERPASS_URLS:
        try:
            data = urlencode({"data": query}).encode("utf-8")
            req = Request(url, data=data, method="POST")
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
            req.add_header("Accept", "application/json")

            with urlopen(req, timeout=MAP_SEARCH_NETWORK_TIMEOUT) as response:
                return json.loads(response.read().decode("utf-8"))

        except Exception as error:
            errors.append(str(error)[:100])

    result.setdefault("degradations", [])
    result["degradations"].append(
        f"Overpass недоступен: {'; '.join(errors[:2])}"
    )

    return {}


__all__ = ["geocode"]
