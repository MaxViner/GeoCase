"""Точки-кандидаты для карты.

Каждая точка — следствие конкретной улики или действия пользователя.
Кандидат несёт радиус неопределённости (bbox), группу ортогонального
канала, уверенность и `next_check`: что сделать, чтобы проверить или
уточнить точку. Кандидаты без координат в этот список не попадают —
они остаются полосами.
"""

from __future__ import annotations

from app.config import (
    GPS_ACCURACY_KM,
    KM_POST_MATCH_RADIUS_KM,
    PLACE_PRECISION_RADIUS_KM,
    PLACE_RADIUS_DEFAULT_KM,
)
from app.services.mapLocalizationService.geo_utils import (
    bbox_from_point,
    number,
)


MAX_CANDIDATES = 12


def radius_for_precision(precision: str | None) -> float:
    key = str(precision or "").casefold().strip()

    return PLACE_PRECISION_RADIUS_KM.get(key, PLACE_RADIUS_DEFAULT_KM)


def build_candidates(
    values: dict,
    geo: dict | None = None,
) -> list[dict]:
    """Собрать ранжированные точки-кандидаты из полей и геокода."""

    values = values if isinstance(values, dict) else {}
    geo = geo if isinstance(geo, dict) else {}

    candidates: list[dict] = []

    candidates.extend(_from_gps(values))
    candidates.extend(_from_km_posts(values, geo))
    candidates.extend(_from_places(values, geo))
    candidates.extend(_from_user_center(values))

    for index, item in enumerate(candidates, start=1):
        item["id"] = f"C{index}"

    candidates.sort(
        key=lambda item: (
            -item["confidence"],
            item["bbox_side_km"],
        ),
    )

    return candidates[:MAX_CANDIDATES]


def _point(
    *,
    label: str,
    latitude,
    longitude,
    radius_km,
    confidence,
    group: str,
    sources: list[str],
    next_check: str,
    cluster_id=None,
    timestamp=None,
    artifact=None,
    extra: dict | None = None,
) -> dict | None:
    latitude = number(latitude)
    longitude = number(longitude)

    if latitude is None or longitude is None:
        return None

    if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
        return None

    radius_km = max(0.05, number(radius_km) or PLACE_RADIUS_DEFAULT_KM)
    bbox = bbox_from_point(latitude, longitude, radius_km)

    if not bbox:
        return None

    item = {
        "label": str(label)[:160],
        "lat": round(latitude, 6),
        "lon": round(longitude, 6),
        "radius_km": round(radius_km, 3),
        "bbox": bbox,
        "bbox_side_km": round(
            max(
                abs(bbox[2] - bbox[0]) * 111.32,
                abs(bbox[3] - bbox[1]) * 111.32,
            ),
            3,
        ),
        "confidence": round(max(0.05, min(0.99, number(confidence) or 0.3)), 3),
        "group": group,
        "sources": sources,
        "next_check": next_check,
        "cluster_id": cluster_id,
        "timestamp": number(timestamp),
        "artifact": artifact,
    }

    if extra:
        item.update(extra)

    return item


def _from_gps(values: dict) -> list[dict]:
    result = []

    for item in values.get("gps_points") or []:
        if not isinstance(item, dict):
            continue

        point = _point(
            label=item.get("label") or "GPS-точка файла",
            latitude=item.get("lat"),
            longitude=item.get("lon"),
            radius_km=item.get("radius_km") or GPS_ACCURACY_KM,
            confidence=item.get("confidence") or 0.95,
            group="geo",
            sources=[str(item.get("origin") or "metadata")],
            next_check="открыть точку на карте и сверить кадр с местностью",
            timestamp=item.get("start"),
            artifact=item.get("artifact"),
        )

        if point:
            result.append(point)

    return result


def _from_km_posts(values: dict, geo: dict) -> list[dict]:
    result = []
    seen = set()

    for item in geo.get("km_post_matches") or []:
        if not isinstance(item, dict):
            continue

        road_ref = str(item.get("road_ref") or "")
        latitude = item.get("lat")
        longitude = item.get("lon")

        if latitude is None or longitude is None:
            continue

        key = (road_ref, round(number(latitude) or 0, 3), round(number(longitude) or 0, 3))

        if key in seen:
            continue

        seen.add(key)

        kms = item.get("kms") or []
        km_text = (
            ", ".join(f"{value:g} км" for value in kms[:3])
            if kms
            else "км не читается"
        )
        label = f"{road_ref or 'дорога'}: {km_text}"

        point = _point(
            label=label,
            latitude=latitude,
            longitude=longitude,
            radius_km=KM_POST_MATCH_RADIUS_KM,
            confidence=0.8 if item.get("matched") else 0.55,
            group="infra",
            sources=["km_post", str(item.get("method") or "overpass")],
            next_check=(
                f"пройти {road_ref or 'дорогу'} и найти столб {km_text}; "
                "сверить с одометрией и соседними кадрами"
            ),
            extra={
                "road_ref": road_ref or None,
                "kms": [number(value) for value in kms[:5]],
                "degraded": bool(item.get("degraded")),
            },
        )

        if point:
            result.append(point)

    # Уже сопоставленные улики (из location_evidence) без нового геокода.
    for item in values.get("road_posts") or []:
        if not isinstance(item, dict):
            continue

        if not item.get("matched"):
            continue

        road_ref = str(item.get("road_ref") or "")
        latitude = item.get("lat")
        longitude = item.get("lon")

        if latitude is None or longitude is None:
            continue

        key = (road_ref, round(number(latitude) or 0, 3), round(number(longitude) or 0, 3))

        if key in seen:
            continue

        seen.add(key)

        km = number(item.get("km"))
        point = _point(
            label=f"{road_ref or 'дорога'}: {km:g} км" if km is not None else road_ref,
            latitude=latitude,
            longitude=longitude,
            radius_km=KM_POST_MATCH_RADIUS_KM,
            confidence=item.get("confidence") or 0.8,
            group="infra",
            sources=[str(item.get("origin") or "km_post")],
            next_check="проверить точку км-столба на карте и сверить с кадрами",
            timestamp=item.get("timestamp"),
            artifact=item.get("artifact"),
            cluster_id=item.get("cluster_id"),
        )

        if point:
            result.append(point)

    return result


def _from_places(values: dict, geo: dict) -> list[dict]:
    result = []
    seen = set()

    pools = [
        geo.get("geocoded_places") or [],
        values.get("place_queries") or [],
    ]

    for pool in pools:
        for item in pool:
            if not isinstance(item, dict):
                continue

            latitude = item.get("lat")
            longitude = item.get("lon")

            if latitude is None or longitude is None:
                continue

            text = " ".join(str(item.get("text") or "").split())

            if not text:
                continue

            key = (round(number(latitude) or 0, 4), round(number(longitude) or 0, 4))

            if key in seen:
                continue

            seen.add(key)

            precision = str(item.get("precision") or "")
            radius_km = radius_for_precision(precision)
            validation = str(item.get("validation") or "unverified")
            confidence = number(item.get("confidence"), 0.4)

            if validation == "confirmed":
                confidence = max(confidence, 0.65)
            else:
                confidence = min(confidence, 0.4)
                radius_km = max(radius_km, PLACE_RADIUS_DEFAULT_KM)

            point = _point(
                label=text,
                latitude=latitude,
                longitude=longitude,
                radius_km=radius_km,
                confidence=confidence,
                group="toponym",
                sources=[
                    str(item.get("kind") or "place_mention"),
                    validation,
                ],
                next_check=(
                    f"открыть «{text[:60]}» на карте и сверить ландшафт "
                    "и ориентиры с кадрами"
                ),
                timestamp=item.get("timestamp"),
                cluster_id=item.get("cluster_id"),
                extra={"precision": precision, "validation": validation},
            )

            if point:
                result.append(point)

    return result


def _from_user_center(values: dict) -> list[dict]:
    center = values.get("center")

    if not isinstance(center, dict):
        return []

    point = _point(
        label="Ручной центр поиска",
        latitude=center.get("lat"),
        longitude=center.get("lon"),
        radius_km=center.get("radius_km") or 5.0,
        confidence=0.7,
        group="user",
        sources=["user"],
        next_check="уточнить область визуально по спутнику",
    )

    return [point] if point else []


__all__ = [
    "MAX_CANDIDATES",
    "build_candidates",
    "radius_for_precision",
]
