"""Объединение геометрического и текстового каналов.

Два канала отвечают на один вопрос разными средствами:

- BEV-канал сравнивает форму местности (дороги, реки, лес, поля)
  с векторной картой и даёт тайл-кандидат с покрытием;
- текстовый канал (map_localization) использует топонимы, адреса,
  км-столбы и метаданные и даёт точки/полосы с уверенностью.

Правило объединения простое и объяснимое: если кандидаты каналов
оказались ближе radius_km друг к другу, это одна гипотеза с двумя
подтверждениями. Совпадение каналов повышает уверенность, а не
перемножает проценты: улики коррелируют, и «0.8 × 0.8 = 0.64»
было бы ложной точностью.

Если каналы расходятся — обе версии остаются в отчёте с пометкой
конфликта. Молча выбирать победителя запрещено.
"""

from __future__ import annotations

import math


DEFAULT_LINK_KM = 5.0
BOOST = 0.2
MAX_CANDIDATES = 8


def fuse(
    bev: list[dict],
    text: dict | None,
    link_km: float = DEFAULT_LINK_KM,
) -> dict:
    """Свести кандидатов BEV и текстового канала в один список."""

    bev_items = [
        _normalize_bev(item)
        for item in (bev or [])
        if isinstance(item, dict)
    ]

    text_items = _text_candidates(text)

    fused: list[dict] = []
    used_text: set[int] = set()

    for item in bev_items:
        matches = []

        for index, candidate in enumerate(text_items):
            distance = _distance_km(item, candidate)

            if distance is None or distance > link_km:
                continue

            matches.append((distance, index, candidate))

        if matches:
            matches.sort(key=lambda entry: entry[0])
            distance, index, candidate = matches[0]
            used_text.add(index)
            item = {
                **item,
                "channels": ["bev", "text"],
                "confidence": round(
                    min(0.95, item["confidence"] + BOOST),
                    3,
                ),
                "text_support": {
                    "label": candidate.get("label"),
                    "distance_km": round(distance, 2),
                    "confidence": candidate.get("confidence"),
                },
            }
        else:
            item = {
                **item,
                "channels": ["bev"],
                "text_support": None,
            }

        fused.append(item)

    for index, candidate in enumerate(text_items):
        if index in used_text:
            continue

        fused.append({
            **candidate,
            "channels": ["text"],
            "bev_support": None,
        })

    fused.sort(
        key=lambda item: (
            -len(item.get("channels") or []),
            -float(item.get("confidence") or 0.0),
        ),
    )
    fused = fused[:MAX_CANDIDATES]

    conflicts = _conflicts(bev_items, text_items, link_km)
    best = fused[0] if fused else None

    return {
        "candidates": fused,
        "best": best,
        "conflicts": conflicts,
        "status": (
            "ok"
            if best
            else "no_data"
        ),
        "channels_agree": bool(
            best and len(best.get("channels") or []) >= 2
        ),
        "note": _note(best, conflicts),
    }


def _normalize_bev(item: dict) -> dict:
    """Кандидат BEV → общий формат."""

    point = item.get("point") or item.get("center") or [None, None]
    lat, lon = _pair(point)
    confidence = _confidence(item)

    if item.get("weak_sketch"):
        # Вырожденный скетч ложится почти на любую дорогу: покрытие
        # 1.0 здесь ничего не подтверждает.
        confidence = min(confidence, 0.25)

    return {
        "id": f"bev-{item.get('tile_xy') or 'tile'}",
        "source": "bev_match",
        "label": (
            "Тайл BEV "
            f"{item.get('tile_xy') or ''}".strip()
        ),
        "lat": lat,
        "lon": lon,
        "radius_km": 1.0,
        "confidence": confidence,
        "tile_xy": item.get("tile_xy"),
        "bbox": item.get("bbox"),
        "videos_agree": item.get("videos_agree"),
        "per_video": item.get("per_video") or [],
        "score": item.get("score"),
        "weak_sketch": bool(item.get("weak_sketch")),
    }


def _text_candidates(text: dict | None) -> list[dict]:
    """Кандидаты map_localization в общем формате."""

    if not isinstance(text, dict):
        return []

    result: list[dict] = []

    coordinates = text.get("coordinates")

    if isinstance(coordinates, dict):
        lat, lon = _pair([coordinates.get("lat"), coordinates.get("lon")])

        if lat is not None and lon is not None:
            result.append({
                "id": "text-point",
                "source": "map_localization",
                "label": coordinates.get("label") or "Точка по уликам",
                "lat": lat,
                "lon": lon,
                "radius_km": float(coordinates.get("radius_km") or 1.0),
                "confidence": float(text.get("confidence") or 0.5),
            })

    for item in text.get("candidates") or []:
        if not isinstance(item, dict):
            continue

        lat, lon = _pair([item.get("lat"), item.get("lon")])

        if lat is None or lon is None:
            continue

        result.append({
            "id": str(item.get("id") or f"text-{len(result)}"),
            "source": "map_localization",
            "label": item.get("label") or "Кандидат по уликам",
            "lat": lat,
            "lon": lon,
            "radius_km": float(item.get("radius_km") or 1.0),
            "confidence": float(item.get("confidence") or 0.4),
            "group": item.get("group"),
        })

    return result


def _conflicts(
    bev: list[dict],
    text: list[dict],
    link_km: float,
) -> list[dict]:
    """Расхождения: BEV-тайл без текстовой поддержки и наоборот."""

    if not bev or not text:
        return []

    conflicts: list[dict] = []

    for item in bev[:3]:
        nearest = min(
            (
                _distance_km(item, candidate)
                for candidate in text
                if _distance_km(item, candidate) is not None
            ),
            default=None,
        )

        if nearest is None or nearest > link_km:
            conflicts.append({
                "kind": "bev_without_text",
                "label": item.get("label"),
                "distance_km": (
                    None if nearest is None else round(nearest, 1)
                ),
            })

    for candidate in text[:3]:
        nearest = min(
            (
                _distance_km(item, candidate)
                for item in bev
                if _distance_km(item, candidate) is not None
            ),
            default=None,
        )

        if nearest is None or nearest > link_km:
            conflicts.append({
                "kind": "text_without_bev",
                "label": candidate.get("label"),
                "distance_km": (
                    None if nearest is None else round(nearest, 1)
                ),
            })

    return conflicts[:6]


def _note(best: dict | None, conflicts: list[dict]) -> str:
    if best is None:
        return "Ни один канал не дал кандидата."

    channels = best.get("channels") or []

    if len(channels) >= 2:
        return (
            "Оба канала указывают на одну окрестность: "
            "форма местности и текстовые улики согласованы."
        )

    if channels == ["bev"]:
        return (
            "Кандидат подтверждён только формой местности; "
            "текстовые улики его не поддержали."
        )

    return (
        "Кандидат подтверждён только текстовыми уликами; "
        "геометрия местности его не поддержала."
    ) + (
        f" Расхождений: {len(conflicts)}."
        if conflicts
        else ""
    )


def _distance_km(first: dict, second: dict) -> float | None:
    """Расстояние между кандидатами по хаверсину."""

    lat1, lon1 = first.get("lat"), first.get("lon")
    lat2, lon2 = second.get("lat"), second.get("lon")

    if None in (lat1, lon1, lat2, lon2):
        return None

    radius = 6371.0088
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    dphi = phi2 - phi1
    dlambda = math.radians(float(lon2) - float(lon1))

    value = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2)
        * math.sin(dlambda / 2.0) ** 2
    )

    return 2.0 * radius * math.asin(min(1.0, math.sqrt(value)))


def _confidence(item: dict) -> float:
    """Уверенность BEV-кандидата из покрытия и согласия видео."""

    score = float(item.get("score") or 0.0)
    agree = int(item.get("videos_agree") or 1)
    value = 0.35 + 0.45 * max(0.0, min(1.0, score)) + 0.1 * (agree - 1)

    return round(max(0.05, min(0.9, value)), 3)


def _pair(value) -> tuple[float | None, float | None]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None, None

    try:
        lat = float(value[0])
        lon = float(value[1])
    except (TypeError, ValueError):
        return None, None

    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None

    return lat, lon


__all__ = ["DEFAULT_LINK_KM", "fuse"]
