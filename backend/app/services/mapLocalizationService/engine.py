"""Ядро привязки к карте: точка съёмки или область поиска.

Чистый Python, ноль моделей и ноль сети: на вход готовый набор
полей ввода (inputs.py), результат геокода (geocode.py) и априорные
полосы (priors.py). На выход — решение «точка или область»,
ранжированные кандидаты, слои GeoJSON и план проверки.

Главный принцип — как у движка гипотез: вывод никогда не бывает
пустым. Если улик нет, остаётся априорная рамка с явной пометкой,
что сузить её можно только добавив поля ввода.
"""

from __future__ import annotations

from app.config import (
    MAP_SEARCH_GROUP_WEIGHTS,
    MIN_AREA_SIDE_KM,
    POINT_AREA_MAX_SIDE_KM,
)
from app.services.mapLocalizationService.candidates import build_candidates
from app.services.mapLocalizationService.geo_utils import (
    area_km2,
    bbox_from_point,
    bbox_of,
    center_of,
    fit_bbox,
    intersect,
    latitude_band,
    max_side_km,
    number,
    polygon_ring,
    union,
)


# Кандидаты этих групп дают точку, а не область.
POINT_GROUPS = ("geo", "infra", "user")

# Уверенность ниже которой кандидат не участвует в области.
MIN_CANDIDATE_CONFIDENCE = 0.35

RESOLUTION_LABELS = {
    "point": "точка съёмки",
    "narrow_area": "узкая область поиска",
    "wide_area": "область поиска",
    "bands": "априорные полосы",
}


def _geojson_bbox(geometry) -> list[float] | None:
    """bbox [w, s, e, n] из GeoJSON Polygon/MultiPolygon."""

    if not isinstance(geometry, dict):
        return None

    coordinates = geometry.get("coordinates")

    if not coordinates:
        return None

    points: list[tuple[float, float]] = []

    def walk(node) -> None:
        if isinstance(node, (list, tuple)):
            if (
                len(node) >= 2
                and isinstance(node[0], (int, float))
                and isinstance(node[1], (int, float))
            ):
                points.append((float(node[0]), float(node[1])))
                return

            for child in node:
                walk(child)

    walk(coordinates)

    if not points:
        return None

    xs = [point[0] for point in points]
    ys = [point[1] for point in points]

    return [min(xs), min(ys), max(xs), max(ys)]


def _river_target(values: dict) -> tuple[float, float]:
    """Целевой диапазон ширины: из улики или класс кейса 5."""

    details = (values.get("hydro_clue") or {}).get("details") or {}
    width = details.get("river_width_m") or values.get("river_width_m")

    if isinstance(width, (list, tuple)) and len(width) >= 2:
        try:
            low = float(width[0])
            high = float(width[1])
        except (TypeError, ValueError):
            low = high = 0.0

        if low > 0 and high > 0:
            return (min(low, high), max(low, high))

    from app.services.geoInspectorService.hydro import RIVER_WIDTH_TARGET_M

    return RIVER_WIDTH_TARGET_M


def _river_layers(
    values: dict,
    candidates: list[dict],
    area,
    zone_geometry,
) -> dict | None:
    """Сетевой поиск рек нужной ширины вокруг опорных точек.

    Канал включается только при подтверждённой воде и ``use_network``.
    Сеть недоступна — возвращает ``None`` (стадия деградирует молча).
    """

    if not values.get("hydro_clue"):
        return None

    if not values.get("use_network", True):
        return None

    try:
        from app.services.geoInspectorService import hydro
    except ImportError:
        return None

    target = _river_target(values)
    parallel_hint = bool(
        ((values.get("hydro_clue") or {}).get("details") or {}).get(
            "parallel_path"
        )
    )
    anchors: list[tuple[float, float]] = []

    for item in _top_candidates(candidates, 1):
        try:
            anchors.append((float(item["lat"]), float(item["lon"])))
        except (TypeError, ValueError):
            continue

    if not anchors and area:
        center = center_of(area)

        if center:
            anchors.append(center)

    if not anchors:
        return None

    collected: dict = {
        "available": True,
        "target_width_m": list(target),
        "zones": [],
        "features": [],
        "rivers": [],
        "intersections": [],
        "parallel_paths": [],
        "parallel_path": False,
    }
    seen: set = set()

    for latitude, longitude in anchors[:1]:
        try:
            data = hydro.river_zones(
                latitude,
                longitude,
                target_width_m=target,
                parallel_path=parallel_hint,
                zone_geometry=zone_geometry,
            )
        except Exception:  # сеть/парсинг — канал молчит
            continue

        if not data:
            continue

        for zone in data.get("zones") or []:
            key = zone.get("id")

            if key in seen:
                continue

            seen.add(key)
            collected["zones"].append(zone)

        for key in ("features", "rivers", "intersections", "parallel_paths"):
            collected[key].extend(data.get(key) or [])

    collected["parallel_path"] = any(
        item.get("parallel_path") for item in collected["rivers"]
    )

    return collected


def localize(
    values: dict,
    geo: dict | None = None,
    priors: dict | None = None,
) -> dict:
    """Главная функция: из полей ввода → координаты или область."""

    values = values if isinstance(values, dict) else {}
    geo = geo if isinstance(geo, dict) else {}
    priors = priors if isinstance(priors, dict) else {}

    degradations: list[str] = []
    conflicts: list[dict] = []

    frame = bbox_of((priors.get("frame") or {}).get("bbox")) or []
    bands = [
        item for item in (priors.get("bands") or [])
        if bbox_of(item.get("bbox"))
    ]

    excluded = [
        bbox_of(item) for item in (values.get("exclude_areas") or [])
    ]
    excluded = [item for item in excluded if item]

    zone_geometry = values.get("zone_geometry")
    zone_bbox = _geojson_bbox(zone_geometry)

    # 1. Сужение рамки: административная граница, затем полоса широт.
    area = list(frame) if frame else None
    steps = []

    region_bbox = bbox_of(geo.get("geocoded_region"))

    if region_bbox:
        narrowed = intersect(area, region_bbox) if area else region_bbox

        if narrowed:
            steps.append({"kind": "region", "bbox": narrowed})
            area = narrowed
        else:
            conflicts.append({
                "kind": "region_band",
                "detail": (
                    "Граница упомянутого региона не пересекается с "
                    "полосой широт из улик — регион, вероятно, назван "
                    "как место действия, а не как место съёмки."
                ),
            })
            degradations.append(
                "Регион и широтная полоса противоречат друг другу: "
                "область оставлена по полосе, регион показан отдельно."
            )
            steps.append({"kind": "region_outside", "bbox": region_bbox})

    if zone_bbox:
        narrowed = intersect(area, zone_bbox) if area else zone_bbox

        if narrowed:
            area = narrowed
            steps.append({"kind": "zone_intersection", "bbox": narrowed})
        else:
            conflicts.append({
                "kind": "zone_area",
                "detail": (
                    "Пересечение зон не совпало с текущей областью: "
                    "зоны показаны отдельным слоем, область не сужена."
                ),
            })
            degradations.append(
                "Зоны противоречат априорной области: область оставлена "
                "по рамке, пересечение зон показано отдельно."
            )

    band = latitude_band(values.get("latitude_band"))

    if band:
        band_bbox = [-180.0, band[0], 180.0, band[1]]
        narrowed = intersect(area, band_bbox) if area else band_bbox

        if narrowed:
            area = narrowed
            steps.append({"kind": "latitude_band", "bbox": narrowed})
        else:
            conflicts.append({
                "kind": "band_band",
                "detail": "Полоса широт не пересекается с текущей областью.",
            })

    # 2. Кандидаты и их отношение к области.
    candidates = build_candidates(values, geo)

    # 2a. 4.4 Реки нужной ширины: зоны вокруг рек и параллельные
    # тропинки. Слой необязательный; без воды канал молчит.
    river_layers = _river_layers(values, candidates, area, zone_geometry)

    if river_layers and river_layers.get("zones"):
        river_bbox = union([
            _geojson_bbox(item.get("geometry"))
            for item in river_layers["zones"]
        ])

        if river_bbox:
            narrowed = intersect(area, river_bbox) if area else river_bbox

            if narrowed:
                area = narrowed
                steps.append({"kind": "river_zone", "bbox": narrowed})
            else:
                conflicts.append({
                    "kind": "river_zone",
                    "detail": (
                        "Реки нужной ширины не пересекаются с текущей "
                        "областью: слой рек показан отдельно, область "
                        "не сужена."
                    ),
                })
                degradations.append(
                    "Речная зона не пересеклась с областью поиска: "
                    "слой показан отдельно, область оставлена прежней."
                )

    for item in candidates:
        item["in_area"] = bool(area and intersect(area, item["bbox"]))
        item["excluded"] = any(
            intersect(item["bbox"], box) for box in excluded
        )

    # 2b. Раздел 6 (TZ 6.3/6.4/6.10): сетевые фильтры кандидатов.
    if values.get("use_network", True) and candidates:
        _section6_filters(values, candidates, conflicts, degradations)

    usable = [
        item for item in candidates
        if item["confidence"] >= MIN_CANDIDATE_CONFIDENCE
        and not item["excluded"]
    ]
    inside = [item for item in usable if item["in_area"]]
    outside = [item for item in usable if not item["in_area"]]

    if outside and area:
        conflicts.append({
            "kind": "candidate_area",
            "detail": (
                f"{len(outside)} точек вне суженной области: "
                + ", ".join(item["label"] for item in outside[:3])[:200]
            ),
        })

    # 3. Область кандидатов.
    candidate_area = union([item["bbox"] for item in inside or usable])

    if candidate_area and area:
        overlap = intersect(area, candidate_area)
    else:
        overlap = candidate_area

    # 4. Решение: точка или область.
    best = _best_candidate(usable)
    resolution, coordinates, final_area, area_kind = _decide(
        best=best,
        inside=inside,
        usable=usable,
        area=area,
        overlap=overlap,
        bands=bands,
        frame=frame,
    )

    # 5. Ограничение ручным радиусом.
    limit_km = number(values.get("max_radius_km"))

    if limit_km and final_area:
        shrunk = _fit(final_area, limit_km)

        if shrunk:
            final_area = shrunk
            steps.append({"kind": "user_limit", "bbox": shrunk})

    # 6. Метрики сужения и уверенность.
    frame_km2 = area_km2(frame) if frame else 0.0
    area_km2_final = area_km2(final_area) if final_area else 0.0
    factor = (
        round(frame_km2 / area_km2_final, 2)
        if area_km2_final > 0 and frame_km2 > 0
        else None
    )

    confidence = _confidence(
        resolution=resolution,
        best=best,
        inside=inside,
        usable=usable,
        bands=bands,
        conflicts=conflicts,
    )

    plan = _plan(
        resolution=resolution,
        best=best,
        usable=usable,
        values=values,
        bands=bands,
        conflicts=conflicts,
    )

    summary = _summary(
        resolution=resolution,
        coordinates=coordinates,
        final_area=final_area,
        confidence=confidence,
        best=best,
        values=values,
    )

    geojson = _geojson(
        frame=frame,
        bands=bands,
        area=final_area,
        area_kind=area_kind,
        candidates=candidates,
        coordinates=coordinates,
        excluded=excluded,
        region_bbox=region_bbox,
        clusters=values.get("clusters") or [],
        resolution=resolution,
        zone_geometry=zone_geometry,
        zone_area=values.get("zone_area_km2"),
        river_features=(river_layers or {}).get("features") or [],
    )

    return {
        "schema_version": 1,
        "resolution": resolution,
        "resolution_label": RESOLUTION_LABELS.get(resolution, resolution),
        "coordinates": coordinates,
        "area": _area_payload(final_area, area_kind, coordinates),
        "frame": {
            "bbox": frame or None,
            "area_km2": frame_km2 or None,
            "side_km": max_side_km(frame) if frame else None,
        },
        "bands": bands,
        "candidates": candidates,
        "clusters": values.get("clusters") or [],
        "hypotheses": (values.get("hypotheses") or [])[:4],
        "excluded": excluded,
        "conflicts": conflicts,
        "narrowing": {
            "frame_km2": frame_km2 or None,
            "area_km2": area_km2_final or None,
            "factor": factor,
            "steps": [item["kind"] for item in steps],
        },
        "confidence": confidence,
        "confidence_label": _confidence_label(confidence),
        "summary": summary,
        "plan": plan,
        "degradations": degradations + list(geo.get("degradations") or []),
        "external_links": _links(coordinates, final_area),
        "geojson": geojson,
        "hydro": _hydro_summary(river_layers),
    }


# ─────────────────────── выбор решения ───────────────────────


def _best_candidate(candidates: list[dict]) -> dict | None:
    if not candidates:
        return None

    return max(
        candidates,
        key=lambda item: (
            MAP_SEARCH_GROUP_WEIGHTS.get(item["group"], 0.2),
            item["confidence"],
        ),
    )


def _decide(
    *,
    best,
    inside: list[dict],
    usable: list[dict],
    area,
    overlap,
    bands: list[dict],
    frame,
) -> tuple[str, dict | None, list[float] | None, str]:
    """Точка, узкая область, широкая область или полосы."""

    # Точка: GPS, км-столб или ручной центр с малым радиусом.
    if best and best["group"] in POINT_GROUPS:
        if (
            best["confidence"] >= 0.65
            and best["radius_km"] <= POINT_AREA_MAX_SIDE_KM
        ):
            coordinates = {
                "lat": best["lat"],
                "lon": best["lon"],
                "radius_km": best["radius_km"],
                "label": best["label"],
                "candidate_id": best["id"],
                "group": best["group"],
                "confidence": best["confidence"],
                "kind": "evidence",
            }
            return (
                "point",
                coordinates,
                best["bbox"],
                "evidence_point",
            )

    # Узкая область: топонимы дают рамку, полоса её подтверждает.
    pool = inside or usable

    if pool:
        target = overlap if (overlap and inside) else union(
            [item["bbox"] for item in pool]
        )

        if target:
            coordinates = _area_point(target, pool)
            return (
                "narrow_area",
                coordinates,
                target,
                "candidate_union",
            )

    # Полосы: одна широкая или несколько вариантов.
    if area and area != frame:
        coordinates = _area_point(area, [])
        return ("wide_area", coordinates, area, "prior_narrowed")

    band_boxes = [item["bbox"] for item in bands]

    if band_boxes:
        target = union(band_boxes)
        coordinates = _area_point(target, [])

        return ("bands", coordinates, target, "prior_bands")

    if frame:
        coordinates = _area_point(frame, [])
        return ("bands", coordinates, frame, "apriori_frame")

    return ("bands", None, None, "no_data")


def _area_point(bbox, pool: list[dict]) -> dict | None:
    """«Предполагаемая точка» — центр области или сильнейшего кандидата."""

    if not bbox:
        return None

    center = center_of(bbox)

    if not center:
        return None

    top = max(pool, key=lambda item: item["confidence"]) if pool else None

    return {
        "lat": top["lat"] if top else center[0],
        "lon": top["lon"] if top else center[1],
        "radius_km": round(max(MIN_AREA_SIDE_KM, max_side_km(bbox) / 2.0), 3),
        "label": (
            f"Центр области поиска (лучшая точка: {top['label']})"
            if top
            else "Центр области поиска"
        ),
        "candidate_id": top["id"] if top else None,
        "group": top["group"] if top else "area",
        "confidence": round(
            (top["confidence"] * 0.8) if top else 0.3,
            3,
        ),
        "kind": "area_center",
    }


def _fit(bbox, limit_km: float) -> list[float] | None:
    """Обрезать область до максимального радиуса, сохраняя центр.

    Пользователь задаёт радиус: итоговая сторона квадрата — 2 × радиус.
    """

    return fit_bbox(bbox, max(MIN_AREA_SIDE_KM, limit_km * 2.0))


# ─────────────────────── уверенность и тексты ───────────────────────


def _confidence(
    *,
    resolution: str,
    best,
    inside: list[dict],
    usable: list[dict],
    bands: list[dict],
    conflicts: list[dict],
) -> float:
    """Уверенность привязки: сила улик минус конфликты."""

    if resolution == "point" and best:
        base = best["confidence"]
    elif best:
        base = min(0.6, best["confidence"])
    else:
        base = 0.18

    # Ортогональное подтверждение: независимые группы в одной области.
    groups = {item["group"] for item in inside or usable}

    if len(groups) >= 3:
        base += 0.12
    elif len(groups) == 2:
        base += 0.06

    if bands and (inside or usable):
        base += 0.05

    if conflicts:
        base -= 0.12 * min(2, len(conflicts))

    if resolution == "bands" and not usable:
        base = min(base, 0.25)

    return round(max(0.05, min(0.95, base)), 3)


def _confidence_label(confidence: float) -> str:
    if confidence >= 0.7:
        return "высокая"

    if confidence >= 0.45:
        return "средняя"

    return "низкая"


def _summary(
    *,
    resolution: str,
    coordinates,
    final_area,
    confidence: float,
    best,
    values: dict,
) -> str:
    if resolution == "point" and coordinates:
        return (
            f"Место съёмки: {coordinates['lat']:.5f}, "
            f"{coordinates['lon']:.5f} ±{coordinates['radius_km']:g} км "
            f"({best['label'] if best else 'улика'}), "
            f"уверенность {_confidence_label(confidence)}."
        )

    if final_area:
        side = max_side_km(final_area)
        size = area_km2(final_area)
        source = best["label"] if best else "априорные признаки"

        return (
            f"Координат недостаточно для точки: область поиска "
            f"≈{side:g} км по большей стороне ({size:g} км²), "
            f"основание — {source}, уверенность "
            f"{_confidence_label(confidence)}."
        )

    filled = [
        item for item in ("gps_points", "place_queries", "road_posts")
        if values.get(item)
    ]

    if filled:
        return (
            "Проверить привязку не удалось: точки вне пересечения "
            "улик. Сузьте область полями ввода."
        )

    return (
        "Геопривязка отсутствует: ни GPS, ни топонимов, ни км-столбов. "
        "Показана априорная область — заполните поля ввода."
    )


def _plan(
    *,
    resolution: str,
    best,
    usable: list[dict],
    values: dict,
    bands: list[dict],
    conflicts: list[dict],
) -> list[dict]:
    """Что делать дальше: проверка точек и чем до_fillить поля."""

    plan: list[dict] = []

    for item in usable[:3]:
        plan.append({
            "kind": "check",
            "title": f"Проверить {item['id']}: {item['label']}",
            "detail": item["next_check"],
            "confidence": item["confidence"],
            "timestamp": item.get("timestamp"),
            "artifact": item.get("artifact"),
            "candidate_id": item["id"],
        })

    for item in conflicts[:2]:
        plan.append({
            "kind": "conflict",
            "title": "Разобрать противоречие улик",
            "detail": item["detail"],
            "confidence": None,
        })

    if not values.get("gps_points"):
        plan.append({
            "kind": "fill",
            "title": "Добавить GPS",
            "detail": (
                "В метаданных файла координат нет: проверить EXIF "
                "исходника, запросить файл с геометками или указать "
                "центр поиска вручную."
            ),
        })

    if not values.get("place_queries"):
        plan.append({
            "kind": "fill",
            "title": "Добавить топонимы",
            "detail": (
                "В речи и на табличках названия мест не найдены: "
                "дослушать кластеры с сильными фрагментами и "
                "доснять/дочитать указатели."
            ),
        })

    if not values.get("road_posts"):
        plan.append({
            "kind": "fill",
            "title": "Добавить км-столбы",
            "detail": (
                "Км-столбы и номера дорог не читались: самые сильные "
                "улики уровня 2, дают точку на трассе."
            ),
        })

    if resolution in ("wide_area", "bands") and bands:
        plan.append({
            "kind": "fill",
            "title": "Сузить полосу широт",
            "detail": (
                "Определить вид или культуру точнее (птицы, деревья, "
                "фенология) и задать окно даты: полоса сужается до "
                "нескольких градусов."
            ),
        })

    if not values.get("use_network", True):
        plan.append({
            "kind": "fill",
            "title": "Включить геокод",
            "detail": (
                "Сетевой геокод выключен: точки по топонимам и дорогам "
                "появятся только после включения Nominatim/OSM."
            ),
        })

    return plan[:8]


# Сколько верхних кандидатов проверять сетью (Overpass дорог/мостов).
SECTION6_MAX_CANDIDATES = 5
# Штраф кандидату, у которого рядом нет видимого в кадре моста.
BRIDGE_MISS_PENALTY = 0.75


def _top_candidates(candidates: list[dict], limit: int) -> list[dict]:
    """Верхние по уверенности кандидаты с координатами (для сети)."""

    scored = [
        item for item in candidates
        if item.get("lat") is not None and item.get("lon") is not None
    ]
    scored.sort(key=lambda item: float(item.get("confidence") or 0.0), reverse=True)

    return scored[:limit]


def _section6_filters(values, candidates, conflicts, degradations) -> None:
    """Сетевые фильтры кандидатов раздела 6 (TZ 6.3/6.4/6.10).

    Меняет confidence кандидатов на месте; сеть недоступна — канал
    молчит (деградирует без падения стадии). Каждый фильтр включается
    только при наличии своего сигнала из ``_section6_signals``.
    """

    if not candidates:
        return

    # 6.3 Класс дороги: в округе кандидата должна быть дорога нужного
    # highway-класса (Overpass). Понижает кандидатов без подтверждения.
    inferred = values.get("road_class_inferred")

    if isinstance(inferred, dict) and inferred.get("highway"):
        try:
            from app.services.geoInspectorService import roads

            targets = _top_candidates(candidates, SECTION6_MAX_CANDIDATES)
            demoted = roads.filter_candidates_by_class(targets, inferred)

            if demoted:
                degradations.append(
                    f"Класс дороги «{inferred.get('class')}» подтверждён "
                    f"не у всех кандидатов: {demoted} понижен(о)."
                )
        except Exception:  # сеть/парсинг — канал молчит
            pass

    # 6.4 Мост на горизонте: если в кадре виден мост, у кандидата рядом
    # должен найтись OSM-мост. Отсутствие моста в кадре ничего не значит.
    if values.get("bridge_visible"):
        try:
            from app.services.geoInspectorService import hydro

            for item in _top_candidates(candidates, SECTION6_MAX_CANDIDATES):
                near = hydro.bridge_near(float(item["lat"]), float(item["lon"]))

                if near:
                    item["bridge_confirmed"] = True
                else:
                    item["confidence"] = round(
                        float(item.get("confidence") or 0.3) * BRIDGE_MISS_PENALTY, 3
                    )
                    item["bridge_miss"] = True
        except Exception:
            pass

    # 6.10 Солнечная ориентация: азимут ближайшей дороги согласуется с
    # азимутом тени из кадра; несовместимый кандидат получает штраф.
    shadow = values.get("shadow_azimuth_deg")

    if shadow is not None:
        try:
            from app.services.geoInspectorService import solar_filter

            targets = _top_candidates(candidates, SECTION6_MAX_CANDIDATES)
            summary = solar_filter.apply_solar_filter(
                targets, {"shadow_azimuth_deg": shadow}
            )

            if summary.get("penalised"):
                degradations.append(
                    f"Азимут дороги не совпал с тенью у {summary['penalised']} "
                    f"кандидатов (допуск {summary.get('tolerance_deg')}°)."
                )
        except Exception:
            pass


def _links(coordinates, bbox) -> list[dict]:
    """Внешние ссылки: открыть область в Яндекс, Google и OSM."""

    center = coordinates or None

    if center is None and bbox:
        middle = center_of(bbox)
        center = {"lat": middle[0], "lon": middle[1]} if middle else None

    if not center:
        return []

    latitude = center["lat"]
    longitude = center["lon"]

    return [
        {
            "title": "OpenStreetMap",
            "url": f"https://www.openstreetmap.org/?mlat={latitude}&mlon={longitude}#map=15/{latitude}/{longitude}",
        },
        {
            "title": "Яндекс.Карты",
            "url": f"https://yandex.ru/maps/?pt={longitude}&ll={longitude},{latitude}&z=15&l=map",
        },
        {
            "title": "Google Maps",
            "url": f"https://www.google.com/maps/search/?api=1&query={latitude},{longitude}",
        },
    ]


def _area_payload(bbox, area_kind: str, coordinates) -> dict | None:
    bbox = bbox_of(bbox)

    if not bbox:
        return None

    return {
        "bbox": bbox,
        "kind": area_kind,
        "label": {
            "evidence_point": "точка улики",
            "candidate_union": "объединение точек-кандидатов",
            "prior_narrowed": "сужение по региону и полосам",
            "prior_bands": "объединение априорных полос",
            "apriori_frame": "априорная рамка",
            "no_data": "нет данных",
        }.get(area_kind, area_kind),
        "area_km2": area_km2(bbox),
        "side_km": max_side_km(bbox),
        "center": list(center_of(bbox)) if center_of(bbox) else None,
        "coordinates_kind": (coordinates or {}).get("kind") if coordinates else None,
    }


# ─────────────────────── GeoJSON-слои ───────────────────────


def _hydro_summary(river_layers) -> dict:
    """Компактная сводка речного канала для результата стадии."""

    if not river_layers:
        return {"available": False}

    rivers = river_layers.get("rivers") or []

    return {
        "available": bool(river_layers.get("available")),
        "target_width_m": river_layers.get("target_width_m"),
        "river_count": len(rivers),
        "width_match_count": sum(
            1 for item in rivers if item.get("match") == "width"
        ),
        "parallel_path": bool(river_layers.get("parallel_path")),
        "rivers": rivers[:6],
    }


def _geojson(
    *,
    frame,
    bands,
    area,
    area_kind: str,
    candidates,
    coordinates,
    excluded,
    region_bbox,
    clusters,
    resolution: str,
    zone_geometry=None,
    zone_area=None,
    river_features=None,
) -> dict:
    features: list[dict] = []

    if frame:
        features.append(_polygon(
            frame,
            layer="frame",
            properties={
                "label": "Начальная рамка поиска",
                "area_km2": area_km2(frame),
            },
        ))

    if region_bbox:
        features.append(_polygon(
            region_bbox,
            layer="region",
            properties={"label": "Граница упомянутого региона"},
        ))

    if zone_geometry:
        features.append({
            "type": "Feature",
            "geometry": zone_geometry,
            "properties": {
                "layer": "zone_intersection",
                "label": "Пересечение зон",
                "area_km2": zone_area,
            },
        })

    for item in bands:
        features.append(_polygon(
            item["bbox"],
            layer="band",
            properties={
                "id": item.get("id"),
                "label": item.get("label"),
                "group": item.get("group"),
                "weight": item.get("weight"),
                "confidence": item.get("confidence"),
                "source": item.get("source"),
            },
        ))

    for item in excluded:
        features.append(_polygon(
            item,
            layer="excluded",
            properties={"label": "Исключено вручную"},
        ))

    if area:
        features.append(_polygon(
            area,
            layer="area",
            properties={
                "label": f"Область поиска: {RESOLUTION_LABELS.get(resolution, resolution)}",
                "kind": area_kind,
                "area_km2": area_km2(area),
                "side_km": max_side_km(area),
                "resolution": resolution,
            },
        ))

    for item in candidates:
        properties = {
            "label": item["label"],
            "id": item["id"],
            "group": item["group"],
            "confidence": item["confidence"],
            "radius_km": item["radius_km"],
            "in_area": item.get("in_area"),
            "excluded": item.get("excluded"),
            "cluster_id": item.get("cluster_id"),
            "timestamp": item.get("timestamp"),
            "next_check": item.get("next_check"),
        }
        features.append(_point(item["lat"], item["lon"], "candidate", properties))

        # Буфер неопределённости, чтобы радиус был виден на карте.
        ring = polygon_ring(item["bbox"])

        if ring:
            features.append({
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [ring]},
                "properties": {
                    "layer": "candidate_area",
                    "id": item["id"],
                    "radius_km": item["radius_km"],
                    "confidence": item["confidence"],
                },
            })

    if coordinates:
        features.append(_point(
            coordinates["lat"],
            coordinates["lon"],
            "target",
            {
                "label": coordinates.get("label"),
                "kind": coordinates.get("kind"),
                "radius_km": coordinates.get("radius_km"),
                "confidence": coordinates.get("confidence"),
            },
        ))

    # 4.4 Реки и зоны вокруг них: отдельные слои, чтобы карта
    # показывала русло, буфер поиска и пересечение с зонами.
    for item in river_features or []:
        if not isinstance(item, dict) or not item.get("geometry"):
            continue

        features.append({
            "type": "Feature",
            "geometry": item["geometry"],
            "properties": dict(item.get("properties") or {}),
        })

    return {
        "type": "FeatureCollection",
        "name": "map_localization",
        "features": features,
        "metadata": {
            "resolution": resolution,
            "area_km2": area_km2(area) if area else None,
            "cluster_count": len(clusters or []),
        },
    }


def _polygon(bbox, layer: str, properties: dict) -> dict:
    ring = polygon_ring(bbox)

    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [ring]} if ring else None,
        "properties": {"layer": layer, **(properties or {})},
    }


def _point(latitude, longitude, layer: str, properties: dict) -> dict:
    return {
        "type": "Feature",
        "geometry": {
            "type": "Point",
            "coordinates": [number(longitude) or 0.0, number(latitude) or 0.0],
        },
        "properties": {"layer": layer, **(properties or {})},
    }


__all__ = ["localize", "RESOLUTION_LABELS"]
