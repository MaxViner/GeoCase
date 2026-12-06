"""Резолвер зон: мягкое пересечение polygon/band/curve/point.

TZ_ZONE_CHANNELS §2:
- пересечение любых четырёх пород;
- вклад в score() через LR по перекрытию/расстоянию;
- снимок воронки с площадью пересечения;
- несовместные зоны дают строку отбраковки, а не пустую область.
- временные окна зон пересекаются; несовместные окна — zone_conflict.
"""

from __future__ import annotations

import math

from app.core.zone import geometry as zg
from app.core.zone.schema import band_geometry, zone_from_evidence

# Потолки те же, что в движке: зона не должна перебивать прямые улики.
LR_POS = 3.0
LR_NEG = 1.5

# Мягкость зоны: небольшой вес, чтобы не ломать ранжирование golden.
ZONE_WEIGHT = 0.25
ZONE_SCALE_KM = 120.0
ZONE_MIN_CONFIDENCE = 0.2
ZONE_MIN_AREA_KM2 = 0.5


def build_zones(evidence, context: dict | None = None) -> list[dict]:
    """Собрать зоны из улик, у которых есть геометрия."""

    zones: list[dict] = []

    for item in evidence or []:
        if not isinstance(item, dict):
            continue

        zone = zone_from_evidence(item, context)

        if zone:
            zones.append(zone)

    return zones


def _public(zone: dict) -> dict:
    return {key: value for key, value in zone.items() if not key.startswith("_")}


def _rejection(
    zones: list[dict],
    message: str,
    kind: str = "zone_conflict",
    support: str = "",
) -> dict:
    sources = [
        str(zone.get("source_table") or zone.get("label") or zone.get("kind"))
        for zone in zones
    ]

    return {
        "kind": kind,
        "sources": sources,
        "message": message,
        "support": support or ", ".join(sources),
        "contradict": message,
    }


def _prior_shape(context: dict | None):
    """Априорная область поиска как shapely-геометрия."""

    if not isinstance(context, dict):
        return None

    region = band_geometry(context.get("bbox") or context.get("region"))

    if not region:
        return None

    return zg.band_shape(region, context)


def _prior_area(context: dict | None) -> float | None:
    shape = _prior_shape(context)

    return zg.area_km2(shape) if shape is not None else None


def _state(
    shape,
    area: float | None,
    active: list[dict],
    rejected: list[dict],
    narrowed: bool,
    prior_area: float | None,
    time_window=None,
    display_shape=None,
) -> dict:
    # ``_shape`` — геометрия для скоринга (не обрезана априором);
    # ``display_shape`` — то, что показываем в воронке/на карте
    # (пересечение внутри априора, если оно есть).
    shown = display_shape if display_shape is not None else shape

    return {
        "_shape": shape,
        "geometry": zg.geojson(shown) if shown is not None else None,
        "area_km2": round(area, 1) if area is not None else None,
        "prior_area_km2": (
            round(prior_area, 1) if prior_area is not None else None
        ),
        "active": [_public(zone) for zone in active],
        "rejected": rejected,
        "narrowed": bool(narrowed),
        "time_window": time_window,
        "bbox": zg.bbox_of(shown) if shown is not None else None,
        "conflict": any(
            item.get("kind") == "zone_conflict" for item in rejected
        ),
    }


def _collect_time_window(active: list[dict]) -> list[str] | None:
    """Пересечение всех time_window активных зон.

    Возвращает пару ISO-дат или None (нет данных).
    """

    windows: list[list[str]] = []

    for zone in active:
        tw = zone.get("time_window")

        if isinstance(tw, (list, tuple)) and len(tw) >= 2:
            windows.append([str(tw[0]), str(tw[1])])

    if not windows:
        return None

    result = windows[0]

    for w in windows[1:]:
        merged = zg.window_span(result, w)

        if merged is None:
            return None

        result = merged

    return result


def resolve(zones, context: dict | None = None) -> dict:
    """Пересечь активные зоны и вернуть состояние для движка/воронки."""

    active: list[dict] = []
    rejected: list[dict] = []

    # 1. Фильтруем по минимальной уверенности.
    filtered: list[dict] = []

    for zone in zones or []:
        if not isinstance(zone, dict):
            continue

        if float(zone.get("confidence") or 0.0) < ZONE_MIN_CONFIDENCE:
            rejected.append(_rejection(
                [zone],
                "низкая уверенность зоны",
                kind="zone_rejected",
            ))
            continue

        shape = zg.shape_for(zone, context)

        if shape is None or shape.is_empty:
            filtered.append(zone)
            continue

        filtered.append({**zone, "_shape": shape})

    if not filtered:
        return _state(
            None, None, [], rejected, False,
            _prior_area(context),
        )

    # 2. Проверяем совместность временных окон.
    # Зоны с непересекающимися окнами — отбраковываются.
    temporal_active: list[dict] = []

    for zone in filtered:
        tw = zone.get("time_window")

        if not tw or not isinstance(tw, (list, tuple)) or len(tw) < 2:
            # Зона без временного окна — совместима со всем.
            temporal_active.append(zone)
            continue

        ok = True

        for other in temporal_active:
            other_tw = other.get("time_window")

            if not other_tw or not isinstance(other_tw, (list, tuple)) or len(other_tw) < 2:
                continue

            overlap = zg.window_overlap(
                [str(tw[0]), str(tw[1])],
                [str(other_tw[0]), str(other_tw[1])],
            )

            if overlap == 0.0:
                rejected.append(_rejection(
                    [zone, other],
                    "временные окна зон не пересекаются",
                    kind="zone_conflict",
                    support=(
                        f"{zone.get('source_table','')} {str(tw[0])}…{str(tw[1])} "
                        f"vs {other.get('source_table','')} "
                        f"{str(other_tw[0])}…{str(other_tw[1])}"
                    ),
                ))
                ok = False
                break

        if ok:
            temporal_active.append(zone)

    if not temporal_active:
        return _state(
            None, None, [], rejected, False,
            _prior_area(context),
        )

    # 3. Пересечение пространственных геометрий.
    # Зоны без пространства (кривая только во времени) участвуют
    # в окне, но не режут площадь.
    shapes = [
        zone["_shape"]
        for zone in temporal_active
        if zone.get("_shape") is not None
    ]
    intersection = zg.intersect(shapes)

    if shapes and (intersection is None or intersection.is_empty):
        rejected.append(_rejection(
            temporal_active,
            "зоны не пересекаются: область поиска не сужается",
        ))

        # Не отдаём пустую область: caller оставляет априор.
        return _state(
            None, None, temporal_active, rejected,
            False, _prior_area(context),
        )

    # Площадь и «сужение» считаем только внутри априора: полоса
    # леса/покрова шире региона иначе даёт площадь больше априорной.
    # Саму геометрию для zone_ll не режем: зона вне априора должна
    # штрафовать неверные гипотезы, а не исчезать.
    prior_shape = _prior_shape(context)
    prior_area = _prior_area(context)
    display_shape = intersection
    inside_prior = False

    if (
        intersection is not None
        and prior_shape is not None
        and not prior_shape.is_empty
    ):
        clipped = intersection.intersection(prior_shape)

        if not clipped.is_empty:
            display_shape = clipped
            inside_prior = True

    area = (
        zg.area_km2(display_shape)
        if display_shape is not None
        else None
    )

    if area is not None and area <= ZONE_MIN_AREA_KM2:
        rejected.append(_rejection(
            temporal_active,
            "площадь пересечения зон ниже порога",
            kind="zone_rejected",
        ))

    time_window = _collect_time_window(temporal_active)
    # Честность сужения: если площадь внутри априора не меньше самого
    # априора, зоны ничего не сузили. Зона вне априора сужением не
    # считается. Временное окно само по себе не делает область уже.
    if area is not None and prior_area is not None:
        narrowed = inside_prior and area < prior_area - 1e-9
    elif area is not None:
        narrowed = True
    else:
        narrowed = bool(temporal_active) and bool(time_window)

    return _state(
        intersection,
        area,
        temporal_active,
        rejected,
        narrowed,
        prior_area,
        time_window,
        display_shape=display_shape,
    )


def snapshot(state: dict | None) -> dict:
    """Сериализуемый снимок для отчёта и воронки (без shapely)."""

    state = state or {}

    return {
        "zone_area_km2": state.get("area_km2"),
        "prior_zone_area_km2": state.get("prior_area_km2"),
        "zone_active": len(state.get("active") or []),
        "zone_rejected": len(state.get("rejected") or []),
        "zone_narrowed": bool(state.get("narrowed")),
        "zone_rejections": list(state.get("rejected") or []),
        "zone_time_window": state.get("time_window"),
        "zone_bbox": state.get("bbox"),
        "zone_geometry": state.get("geometry"),
    }


def _time_ll(hypo_time, state: dict | None) -> tuple[float, dict | None]:
    """Вклад временного окна зон в LL гипотезы.

    Работает даже когда пространственного пересечения нет:
    дата гипотезы вне окна зон — отрицательный вклад.
    """

    if not state:
        return 0.0, None

    zone_window = state.get("time_window")

    if not zone_window:
        return 0.0, None

    if not hypo_time:
        return 0.0, None

    overlap = zg.window_overlap(
        [str(hypo_time[0]), str(hypo_time[1])],
        [str(zone_window[0]), str(zone_window[1])],
    )

    if overlap is None:
        return 0.0, None

    if overlap > 0:
        value = math.log(LR_POS) * ZONE_WEIGHT * (0.2 + 0.8 * overlap)
    else:
        # Дата гипотезы полностью вне окна зон — штраф.
        value = -math.log(LR_NEG) * ZONE_WEIGHT

    return round(value, 4), {
        "time_overlap": round(overlap, 3),
        "zone_time_window": list(zone_window),
    }


def zone_ll(
    hypo_region,
    state: dict | None,
    context: dict | None = None,
    hypo_time=None,
) -> tuple[float, dict | None]:
    """Мягкий вклад зоны в LL гипотезы.

    Пространственная часть считается по перекрытию/расстоянию;
    временная — по перекрытию окон. Если пространственной зоны
    нет, остаётся только временный вклад.

    Возвращает ``(llr, info)``. Если зоны нет — ``(0.0, None)``.
    """

    if not state:
        return 0.0, None

    zone_shape = state.get("_shape")
    total = 0.0
    info: dict = {}

    if zone_shape is not None and not zone_shape.is_empty:
        region = band_geometry(hypo_region)

        if region:
            hypo_shape = zg.band_shape(region, context)

            if hypo_shape is not None and not hypo_shape.is_empty:
                intersection = hypo_shape.intersection(zone_shape)
                zone_area = zg.area_km2(zone_shape)
                overlap = (
                    zg.area_km2(intersection) / zone_area
                    if zone_area > 0
                    else 0.0
                )

                center = zg.center_of(hypo_shape)

                if center is not None:
                    distance = zg.distance_km(
                        center[0], center[1], zone_shape
                    )

                    if overlap > 0:
                        value = (
                            math.log(LR_POS)
                            * ZONE_WEIGHT
                            * (0.2 + 0.8 * overlap)
                            * math.exp(-distance / ZONE_SCALE_KM)
                        )
                    else:
                        value = (
                            -math.log(LR_NEG)
                            * ZONE_WEIGHT
                            * (1.0 - math.exp(-distance / ZONE_SCALE_KM))
                        )

                    total += value
                    info = {
                        "overlap": round(overlap, 3),
                        "distance_km": round(distance, 1),
                        "zone_area_km2": round(zone_area, 1),
                    }

    time_value, time_info = _time_ll(hypo_time, state)

    if time_info is not None:
        total += time_value
        info.update(time_info)

    if not info:
        return 0.0, None

    return round(total, 4), info


__all__ = [
    "LR_NEG",
    "LR_POS",
    "ZONE_MIN_AREA_KM2",
    "ZONE_MIN_CONFIDENCE",
    "ZONE_SCALE_KM",
    "ZONE_WEIGHT",
    "build_zones",
    "resolve",
    "snapshot",
    "zone_ll",
]
