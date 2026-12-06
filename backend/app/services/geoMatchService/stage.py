"""Стадия geo_match: BEV-скетч, OSM и объединение каналов.

Порядок работы:
1. кадры visual_analysis + траектория place_profile → скетч в метрах;
2. скетч × тайлы OSM → кандидаты по форме местности;
3. кандидаты BEV + кандидаты map_localization → один итоговый список;
4. артефакты: geo_match.json, geo_match.geojson, geo_match_sketch.png.

Стадия стоит последней: она не пересчитывает улики, а сводит два
независимых канала. Если OSM-индекс не собран или масок нет,
стадия честно сообщает деградацию и не выдаёт пустоту за результат.
"""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import numpy as np

from app import config
from app.services.geoMatchService import masks as masks_module
from app.services.geoMatchService.consensus import locate
from app.services.geoMatchService.fusion import fuse
from app.services.geoMatchService.osm import lonlat_to_local
from app.services.geoMatchService.osm_store import load_index
from app.services.geoMatchService.projection import Camera, build_sketch
from app.services.geoMatchService.render import render_bev_mask_png, render_sketch_png
from app.services.geoMatchService.sketch import Sketch
from app.storage import StorageService
from app.utils.observations import observation


SCHEMA_VERSION = 1
ARTIFACT_NAME = "geo_match.json"
GEOJSON_NAME = "geo_match.geojson"
SKETCH_PNG = "geo_match_sketch.png"
MASK_PNG = "geo_match_mask.png"

DEFAULT_ORIGIN = (35.9, 57.0)
MAX_FRAMES = 80


def extract_geo_match(
    storage: StorageService,
    stages: dict,
    options: dict | None = None,
    progress=None,
) -> dict:
    """Сопоставить форму местности с OSM и свести каналы."""

    del options
    started = time.perf_counter()
    tick = progress or (lambda percent, message=None: None)

    if not getattr(config, "GEO_MATCH_ENABLED", True):
        return _degraded(
            storage,
            "геометрический канал отключён (GEO_MATCH_ENABLED=false)",
            started,
        )

    tick(5, "Собираю кадры и траекторию")

    frames = _frames(stages)
    trajectory = _trajectory(stages)
    origin = _origin(stages)

    if not frames:
        return _degraded(
            storage,
            "нет кадров visual_analysis: BEV-скетч не построен",
            started,
        )

    tick(20, "Строю BEV-скетч")

    payload, mask_source = _frame_payload(storage, frames, trajectory)
    sketch = build_sketch(
        payload,
        Camera(
            width=int(payload[0].get("img_w") or 1920),
            height=int(payload[0].get("img_h") or 1080),
            fov_deg=float(payload[0].get("fov_deg") or 60.0),
        ),
    )
    sketch.video_id = "video-0"

    if not sketch.polylines:
        return _degraded(
            storage,
            "в кадрах нет масок дорог/рек: BEV-скетч пуст",
            started,
            mask_source=mask_source,
        )

    tick(45, "Загружаю индекс OSM")

    bbox_m = _search_bbox(stages, origin)
    layers, index_note = _load_layers(_bbox_lonlat(bbox_m, origin))

    if not layers:
        result = _degraded(
            storage,
            index_note or "индекс OSM не найден",
            started,
            mask_source=mask_source,
            sketch=sketch,
        )
        result["bev_candidates"] = []
        result["fusion"] = fuse([], _text_result(stages))
        result["artifact"] = _save(storage, result)
        return result

    tick(60, "Сопоставляю скетч с тайлами OSM")

    quality = sketch.quality()
    bev = locate(
        [sketch],
        layers,
        origin,
        tile_m=float(getattr(config, "GEO_MATCH_TILE_M", 2000.0)),
        top_k=5,
        bbox_m=bbox_m,
    )

    if not quality["sufficient"]:
        # Покрытие 1.0 на коротком вырожденном скетче ничего не
        # значит: такую геометрию нельзя выдавать за подтверждение.
        bev = {
            **bev,
            "status": "weak_sketch",
            "reason": quality["reason"],
            "candidates": [
                {**item, "weak_sketch": True}
                for item in (bev.get("candidates") or [])
            ],
        }

    tick(85, "Объединяю геометрический и текстовый каналы")

    text = _text_result(stages)
    merged = fuse(bev.get("candidates") or [], text)

    tick(95, "Сохраняю артефакты")

    sketch_png = None
    mask_png = None

    # Чистая BEV-маска: тёмный фон, белые дороги и здания. Именно
    # этот вид идёт на слайд и сопоставляется глазом с картой.
    try:
        mask_png = render_bev_mask_png(
            storage.run_path(MASK_PNG),
            sketch,
        )
    except Exception:  # noqa: BLE001
        mask_png = None

    try:
        sketch_png = render_sketch_png(
            storage.run_path(SKETCH_PNG),
            sketch,
            layers,
            origin,
            # Окно под габарит скетча: фиксированные 30 км превращают
            # скетч в 30 м в точку.
            radius_km=None,
        )
    except Exception:
        sketch_png = None

    result = {
        "schema_version": SCHEMA_VERSION,
        "status": merged["status"],
        "summary": merged["note"],
        "origin": {"lon": origin[0], "lat": origin[1]},
        "mask_source": mask_source,
        "sketch": {**_sketch_stats(sketch), "quality": quality},
        "bev_status": bev.get("status"),
        "bev_reason": bev.get("reason"),
        "bev_candidates": bev.get("candidates") or [],
        "bev_tiles_checked": bev.get("tiles_checked"),
        "text_channel": {
            "available": bool(text),
            "candidates": len((text or {}).get("candidates") or []),
            "resolution": (text or {}).get("resolution"),
        },
        "fusion": merged,
        "candidates": merged["candidates"],
        "best": merged["best"],
        "conflicts": merged["conflicts"],
        "degradations": (
            ([] if layers else [index_note])
            + ([] if quality["sufficient"] else [
                f"скетч непригоден для матчинга: {quality['reason']}"
            ])
            + ([] if mask_source == "segformer" else [
                (
                    "маски SegFormer не найдены: дорога взята "
                    "Hough-детектором по пикселям"
                    if mask_source == "hough_road"
                    else "маски SegFormer не найдены: использован "
                    "fallback по bbox/полигонам"
                )
            ])
        ),
        "artifact": None,
        "sketch_png": (
            storage.relative(Path(sketch_png)).replace("\\", "/")
            if sketch_png
            else None
        ),
        "mask_png": (
            storage.relative(Path(mask_png)).replace("\\", "/")
            if mask_png
            else None
        ),
        "timings_ms": int((time.perf_counter() - started) * 1000),
        "observations": _observations(merged, sketch, mask_source),
        "note": (
            "Итог сводит форму местности (BEV) и текстовые улики. "
            "Координаты — гипотеза, требующая ручной проверки."
        ),
    }

    result["artifact"] = _save(storage, result)
    _save_geojson(storage, merged)

    if (
        merged.get("best")
        and len(merged["best"].get("channels") or []) >= 2
        and float(merged["best"].get("confidence") or 0.0) >= 0.6
        and not merged["best"].get("weak_sketch")
        and not _has_point_result(storage)
    ):
        storage.save_result({
            "schema_version": SCHEMA_VERSION,
            "status": "point",
            "latitude": merged["best"]["lat"],
            "longitude": merged["best"]["lon"],
            "radius_km": merged["best"].get("radius_km"),
            "confidence": merged["best"]["confidence"],
            "label": merged["best"].get("label"),
            "summary": merged["note"],
            "channels": merged["best"].get("channels"),
            "artifact": result["artifact"],
            "source": "geo_match",
        })

    tick(100, merged["note"])

    return result


def _degraded(
    storage: StorageService,
    reason: str,
    started: float,
    mask_source: str = "none",
    sketch: Sketch | None = None,
) -> dict:
    """Честный отказ стадии с причиной и пустыми кандидатами."""

    result = {
        "schema_version": SCHEMA_VERSION,
        "status": "degraded",
        "summary": reason,
        "origin": None,
        "mask_source": mask_source,
        "sketch": _sketch_stats(sketch) if sketch else None,
        "bev_status": "skipped",
        "bev_reason": reason,
        "bev_candidates": [],
        "bev_tiles_checked": 0,
        "text_channel": {"available": False, "candidates": 0},
        "fusion": {"candidates": [], "best": None, "conflicts": []},
        "candidates": [],
        "best": None,
        "conflicts": [],
        "degradations": [reason],
        "artifact": None,
        "sketch_png": None,
        "timings_ms": int((time.perf_counter() - started) * 1000),
        "observations": [
            observation(
                source="geo_match",
                start=0.0,
                end=0.0,
                text=reason,
                extractor="geo-match:degraded",
                data={"kind": "geo_match_degraded"},
            )
        ],
        "note": reason,
    }

    result["artifact"] = _save(storage, result)

    return result


def _frames(stages: dict) -> list[dict]:
    visual = (stages.get("visual_analysis") or {}).get("result") or {}

    return [
        frame
        for frame in visual.get("frames") or []
        if isinstance(frame, dict) and frame.get("artifact")
    ]


def _trajectory(stages: dict) -> dict:
    profile = (stages.get("place_profile") or {}).get("result") or {}

    return ((profile.get("odometry") or {}).get("trajectory") or {})


def _frame_payload(
    storage: StorageService,
    frames: list[dict],
    trajectory: dict,
) -> tuple[list[dict], str]:
    """Кадры → вход build_sketch и источник масок."""

    points = trajectory.get("points") or []
    headings = trajectory.get("headings_deg") or []
    scale = _scale_m(trajectory)
    step = max(1, len(frames) // MAX_FRAMES)
    selected = frames[::step][:MAX_FRAMES]

    payload: list[dict] = []
    mask_source = "none"
    any_real_mask = False
    hough_used = False

    for index, frame in enumerate(selected):
        real = masks_module.load_frame_masks(
            storage,
            frame.get("artifact"),
        )
        frame_lines: dict[str, list] = {}

        if real:
            any_real_mask = True
            masks = real
        else:
            masks = masks_module.fallback_masks(frame)

            # Семантика не всегда узнаёт дорогу (асфальт под острым
            # углом ADE20K относит к earth/rock). Тогда пробуем
            # геометрический детектор дороги по пикселям кадра.
            if "road" not in masks:
                kind, shape = _hough_road(storage, frame)

                if kind == "contour" and shape:
                    masks = {**masks, "road": [shape]}
                    hough_used = True
                elif kind == "line" and shape:
                    frame_lines["road"] = [shape]
                    hough_used = True

        size = frame.get("size") or [1920, 1080]
        pos, yaw = _pose(index, len(selected), points, headings, scale)

        entry = {
            "masks": masks,
            "detections": _detections(frame),
            "pos": [pos[0], pos[1]],
            "yaw_deg": yaw,
            "pitch_deg": frame.get("pitch_deg"),
            "img_w": int(size[0]),
            "img_h": int(size[1]),
            "fov_deg": float(frame.get("fov_deg") or 60.0),
        }

        if frame_lines:
            entry["lines"] = frame_lines

        payload.append(entry)

    if any_real_mask:
        mask_source = "segformer"
    elif hough_used:
        mask_source = "hough_road"
    elif payload:
        mask_source = "fallback"

    return payload, mask_source


def _hough_road(
    storage: StorageService,
    frame: dict,
) -> tuple[str, list[list[int]]]:
    """Дорога по пикселям кадра (Hough): ("contour"|"line", точки)."""

    artifact = frame.get("artifact")

    if not artifact:
        return "", []

    try:
        path = storage.resolve(artifact)
    except ValueError:
        return "", []

    if not path.is_file():
        return "", []

    import cv2

    image = cv2.imdecode(
        np.fromfile(str(path), dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )

    if image is None:
        return "", []

    return masks_module.road_from_frame(image)


def _detections(frame: dict) -> list[dict]:
    """Якоря кадра: гео-улики и объекты с рамками."""

    result: list[dict] = []

    for clue in frame.get("geo_clues") or []:
        bbox = clue.get("bbox")

        if not bbox or len(bbox) != 4:
            continue

        result.append({
            "cls": clue.get("type") or clue.get("label") or "clue",
            "label": clue.get("label_ru") or clue.get("label"),
            "bbox": bbox,
            "conf": clue.get("confidence") or 0.5,
        })

    return result[:20]


def _pose(
    index: int,
    total: int,
    points: list,
    headings: list,
    scale: float,
) -> tuple[tuple[float, float], float]:
    """Позиция и курс кадра по траектории."""

    if not points:
        return (0.0, 0.0), 0.0

    ratio = index / max(total - 1, 1)
    position = min(len(points) - 1, int(round(ratio * (len(points) - 1))))
    point = points[position]

    if not isinstance(point, (list, tuple)) or len(point) < 2:
        return (0.0, 0.0), 0.0

    try:
        x = float(point[0]) * scale
        y = float(point[2] if len(point) > 2 else point[1]) * scale
    except (TypeError, ValueError):
        return (0.0, 0.0), 0.0

    yaw = 0.0

    if headings:
        yaw = float(headings[min(position, len(headings) - 1)])

    return (x, y), yaw


def _scale_m(trajectory: dict) -> float:
    """Метров в одной условной единице траектории.

    Одометрия v1 (recoverPose) даёт путь без масштаба: m_per_unit=1
    при confidence=0 означает «единицы — не метры». Тогда шаг
    переводим по типовой скорости ходьбы и интервалу между кадрами:
    это единственная доступная метрология, и она даёт верный порядок
    (иначе 24 шага превращаются в 24 метра за пять минут ходьбы).
    """

    scale = trajectory.get("scale") or {}

    try:
        value = float(scale.get("m_per_unit") or 1.0)
    except (TypeError, ValueError):
        value = 1.0

    try:
        confidence = float(scale.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0

    if confidence <= 0.0:
        estimated = _walk_scale(trajectory)

        if estimated is not None:
            return estimated

    return max(0.05, min(50.0, value))


# Темп ходьбы с камерой в руке: 1.2–1.4 м/с. Берём середину.
WALK_SPEED_M_S = 1.3
WALK_SCALE_MIN_M = 0.3
WALK_SCALE_MAX_M = 25.0


def _walk_scale(trajectory: dict) -> float | None:
    """Шаг одометрии в метрах по скорости ходьбы и таймстампам.

    Каждый шаг траектории — смещение между двумя отобранными
    кадрами. Зная интервал между ними и темп ходьбы, получаем
    метры на единицу. Работает только когда таймстампы есть и
    шаг один (recoverPose нормирует вектор перемещения до 1).
    """

    stamps = [
        float(value)
        for value in (trajectory.get("timestamps") or [])
        if isinstance(value, (int, float)) and math.isfinite(float(value))
    ]

    if len(stamps) < 3:
        return None

    deltas = [
        second - first
        for first, second in zip(stamps, stamps[1:])
        if second - first > 0
    ]

    if len(deltas) < 2:
        return None

    step_m = WALK_SPEED_M_S * float(np.median(deltas))

    if not WALK_SCALE_MIN_M <= step_m <= WALK_SCALE_MAX_M:
        return None

    return round(step_m, 3)


def _origin(stages: dict) -> tuple[float, float]:
    """Центр рабочей зоны: карта → точка карты → GPS → Тверская область."""

    localization = (stages.get("map_localization") or {}).get("result") or {}
    area = localization.get("area") or {}
    center = area.get("center") or area.get("centroid")

    pair = _pair(center)

    if pair:
        return pair

    coordinates = localization.get("coordinates")

    if isinstance(coordinates, dict):
        try:
            lon = float(coordinates.get("lon"))
            lat = float(coordinates.get("lat"))
        except (TypeError, ValueError):
            lon = lat = None

        if (
            lon is not None
            and lat is not None
            and -180.0 <= lon <= 180.0
            and -90.0 <= lat <= 90.0
        ):
            return lon, lat

    metadata = (stages.get("metadata") or {}).get("result") or {}

    for key in ("gps", "coordinates", "location"):
        pair = _pair(metadata.get(key))

        if pair:
            return pair

    return (
        float(getattr(config, "GEO_MATCH_ORIGIN_LON", DEFAULT_ORIGIN[0])),
        float(getattr(config, "GEO_MATCH_ORIGIN_LAT", DEFAULT_ORIGIN[1])),
    )


def _pair(value) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None

    try:
        lon = float(value[0])
        lat = float(value[1])
    except (TypeError, ValueError):
        return None

    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return None

    return lon, lat


def _search_bbox(
    stages: dict,
    origin: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Рабочая зона в локальных метрах.

    Если карта уже сузила область, ищем внутри неё (с запасом 2 км).
    Иначе — круг радиуса GEO_MATCH_RADIUS_KM вокруг центра.
    """

    localization = (stages.get("map_localization") or {}).get("result") or {}
    area = localization.get("area") or {}
    bbox = area.get("bbox")

    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        try:
            lon1, lat1, lon2, lat2 = (float(value) for value in bbox)
        except (TypeError, ValueError):
            lon1 = lat1 = lon2 = lat2 = None

        if None not in (lon1, lat1, lon2, lat2):
            x1, y1 = lonlat_to_local(lon1, lat1, origin)
            x2, y2 = lonlat_to_local(lon2, lat2, origin)
            pad = 2000.0

            return (
                min(x1, x2) - pad,
                min(y1, y2) - pad,
                max(x1, x2) + pad,
                max(y1, y2) + pad,
            )

    radius = float(getattr(config, "GEO_MATCH_RADIUS_KM", 30.0)) * 1000.0

    return (-radius, -radius, radius, radius)


def _bbox_lonlat(
    bbox_m: tuple[float, float, float, float],
    origin: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Локальный bbox → (min_lon, min_lat, max_lon, max_lat)."""

    from app.services.geoMatchService.osm import local_to_lonlat

    min_lon, min_lat = local_to_lonlat(bbox_m[0], bbox_m[1], origin)
    max_lon, max_lat = local_to_lonlat(bbox_m[2], bbox_m[3], origin)

    return min_lon, min_lat, max_lon, max_lat


def _load_layers(
    bbox: tuple[float, float, float, float] | None = None,
) -> tuple[dict, str | None]:
    """Слои OSM из индекса, путь — config или переменная окружения."""

    path = os.getenv("GEO_MATCH_OSM_INDEX") or getattr(
        config,
        "GEO_MATCH_OSM_INDEX",
        None,
    )

    if not path:
        return {}, (
            "индекс OSM не задан: укажите GEO_MATCH_OSM_INDEX "
            "или config.GEO_MATCH_OSM_INDEX"
        )

    candidate = Path(path)

    if not candidate.is_file():
        return {}, f"файл индекса OSM не найден: {candidate}"

    try:
        layers = load_index(candidate, bbox=bbox)
    except Exception as error:  # noqa: BLE001
        return {}, f"не удалось прочитать индекс OSM: {str(error)[:200]}"

    if not layers:
        return {}, "индекс OSM пуст: в нём нет дорог/рек/угодий"

    return layers, None


def _text_result(stages: dict) -> dict | None:
    result = (stages.get("map_localization") or {}).get("result")

    return result if isinstance(result, dict) else None


def _sketch_stats(sketch: Sketch | None) -> dict | None:
    if sketch is None:
        return None

    bbox = sketch.bbox()
    buildings = [
        polygon for polygon in sketch.polygons
        if polygon.kind == "building"
    ]

    return {
        "polylines": len(sketch.polylines),
        "polygons": len(sketch.polygons),
        "buildings": len(buildings),
        "points": len(sketch.points),
        "length_m": round(sketch.length_m(), 1),
        "bbox": (
            [round(value, 1) for value in bbox]
            if bbox
            else None
        ),
        "kinds": sorted(
            {line.kind for line in sketch.polylines}
            | {polygon.kind for polygon in sketch.polygons}
        ),
    }


def _observations(
    merged: dict,
    sketch: Sketch,
    mask_source: str,
) -> list[dict]:
    """Наблюдения стадии: скетч, кандидаты, конфликты."""

    items = [
        observation(
            source="geo_match",
            start=0.0,
            end=0.0,
            text=(
                "BEV-скетч: "
                f"{len(sketch.polylines)} линий, "
                f"{round(sketch.length_m())} м, "
                f"якорей {len(sketch.points)}; "
                f"маски: {mask_source}."
            ),
            extractor="geo-match:sketch",
            data={
                "kind": "bev_sketch",
                "mask_source": mask_source,
                **_sketch_stats(sketch),
            },
        )
    ]

    for item in merged.get("candidates") or []:
        if item.get("lat") is None or item.get("lon") is None:
            continue

        items.append(
            observation(
                source="geo_match",
                start=0.0,
                end=0.0,
                text=(
                    f"{item.get('label')}: "
                    f"{float(item['lat']):.5f}, {float(item['lon']):.5f} "
                    f"±{item.get('radius_km')} км "
                    f"(каналы: {', '.join(item.get('channels') or [])})"
                ),
                extractor="geo-match:candidate",
                data={
                    "kind": "geo_match_candidate",
                    "channels": item.get("channels"),
                    "confidence": item.get("confidence"),
                    "tile_xy": item.get("tile_xy"),
                },
            )
        )

    return items[:12]


def _save(storage: StorageService, result: dict) -> str:
    path = storage.save_json(ARTIFACT_NAME, result)

    return storage.relative(path).replace("\\", "/")


def _save_geojson(storage: StorageService, merged: dict) -> None:
    features = []

    for item in merged.get("candidates") or []:
        if item.get("lat") is None or item.get("lon") is None:
            continue

        features.append({
            "type": "Feature",
            "properties": {
                "label": item.get("label"),
                "channels": item.get("channels"),
                "confidence": item.get("confidence"),
                "tile_xy": item.get("tile_xy"),
            },
            "geometry": {
                "type": "Point",
                "coordinates": [item["lon"], item["lat"]],
            },
        })

    storage.save_text(
        GEOJSON_NAME,
        json.dumps(
            {"type": "FeatureCollection", "features": features},
            ensure_ascii=False,
            indent=2,
        ),
    )


def _has_point_result(storage: StorageService) -> bool:
    """Не перезаписывать более точную точку map_localization."""

    try:
        result = storage.read_result()
    except Exception:  # noqa: BLE001
        return False

    return bool(
        isinstance(result, dict)
        and result.get("status") == "point"
        and result.get("latitude") is not None
    )


__all__ = ["extract_geo_match", "SCHEMA_VERSION"]
