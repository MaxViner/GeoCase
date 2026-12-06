"""Тайлирование карты и консенсус нескольких видео.

Полный перебор области нереален: 84 000 км² — это больше 20 000
тайлов по 2×2 км. Поэтому сначала дешёвый предфильтр (есть дорога,
есть вода/лес, длина дорог), затем грубое сопоставление на
разрешении 10 м, и только финалисты уточняются на 5 м.

Консенсус: тайл считается кандидатом, если его подтвердили хотя бы
два видео (или один, но с очень высоким покрытием). Это защита от
самоподобия средней полосы: «дорога + лес + река» встречается
тысячи раз.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.services.geoMatchService.matcher import (
    MapRaster,
    MatchResult,
    match_sketch,
    rasterize_layers,
)
from app.services.geoMatchService.osm import (
    local_to_lonlat,
    lonlat_to_local,
    tile_layers,
)
from app.services.geoMatchService.sketch import Sketch


COARSE_RESOLUTION_M = 10.0
FINE_RESOLUTION_M = 5.0
COARSE_ANGLES = tuple(range(0, 360, 20))
FINE_SPAN_DEG = 10.0
FINE_STEP_DEG = 2.5
MIN_COVERAGE = 0.6
MIN_TILE_ROAD_M = 400.0
MAX_TILES = 160
MAX_FINE_TILES = 24


@dataclass
class TileCandidate:
    """Тайл, прошедший предфильтр."""

    key: tuple[int, int]
    bbox: tuple[float, float, float, float]
    layers: dict
    road_m: float
    kinds: tuple[str, ...]


def filter_layers(
    layers: dict,
    origin: tuple[float, float],
    bbox_m: tuple[float, float, float, float],
) -> dict:
    """Оставить объекты, чей габарит пересекает рабочую зону.

    Полный индекс Тверской области — больше миллиона объектов.
    Раскладывать их все по тайлам дорого и бессмысленно: поиск идёт
    в уже суженной области.
    """

    min_x, min_y, max_x, max_y = bbox_m
    result: dict = {}

    for kind, lines in layers.items():
        kept = []

        for line in lines:
            if len(line) < 2:
                continue

            xs = []
            ys = []

            for lon, lat in line:
                x, y = lonlat_to_local(lon, lat, origin)
                xs.append(x)
                ys.append(y)

            if (
                max(xs) < min_x
                or min(xs) > max_x
                or max(ys) < min_y
                or min(ys) > max_y
            ):
                continue

            kept.append(line)

        if kept:
            result[kind] = kept

    return result


def preselect_tiles(
    layers: dict,
    origin: tuple[float, float],
    tile_m: float = 2000.0,
    max_tiles: int = MAX_TILES,
    min_road_m: float = MIN_TILE_ROAD_M,
) -> list[TileCandidate]:
    """Тайлы, где вообще есть за что зацепиться.

    Требуется дорога (иначе BEV-скетч не с чем сравнивать) и
    минимальная суммарная длина дорог: крошечный огрызок в углу
    тайла даёт случайные совпадения.
    """

    tiles = tile_layers(layers, origin, tile_m=tile_m)
    candidates: list[TileCandidate] = []

    for tile in tiles:
        tile_data = tile["layers"]
        road_m = _lines_length(tile_data.get("road") or [], origin)

        if road_m < min_road_m:
            continue

        kinds = tuple(
            kind
            for kind in ("road", "river", "forest", "field", "water")
            if tile_data.get(kind)
        )

        candidates.append(TileCandidate(
            key=tile["key"],
            bbox=tile["bbox"],
            layers=tile_data,
            road_m=road_m,
            kinds=kinds,
        ))

    candidates.sort(key=lambda item: -item.road_m)

    return candidates[:max_tiles]


def locate(
    sketches: list[Sketch],
    layers: dict,
    origin: tuple[float, float],
    tile_m: float = 2000.0,
    top_k: int = 5,
    max_tiles: int = MAX_TILES,
    bbox_m: tuple[float, float, float, float] | None = None,
) -> dict:
    """Сопоставить скетчи с тайлами и вернуть ранжированные кандидаты."""

    if not sketches:
        return {
            "status": "empty",
            "reason": "нет скетчей для сопоставления",
            "candidates": [],
        }

    if not layers:
        return {
            "status": "no_map",
            "reason": "слои OSM не загружены",
            "candidates": [],
        }

    if bbox_m is not None:
        layers = filter_layers(layers, origin, bbox_m)

        if not layers:
            return {
                "status": "no_map",
                "reason": "в рабочей зоне нет объектов OSM",
                "candidates": [],
            }

    tiles = preselect_tiles(
        layers,
        origin,
        tile_m=tile_m,
        max_tiles=max_tiles,
    )

    if not tiles:
        return {
            "status": "no_tiles",
            "reason": "в области поиска нет тайлов с дорогами",
            "candidates": [],
        }

    coarse = _coarse_pass(sketches, tiles, origin)

    if not coarse:
        return {
            "status": "no_match",
            "reason": "ни один тайл не набрал минимальное покрытие",
            "candidates": [],
        }

    fine_keys = [
        item["key"]
        for item in coarse[:MAX_FINE_TILES]
    ]

    by_key = {tile.key: tile for tile in tiles}
    refined = _fine_pass(
        sketches,
        [by_key[key] for key in fine_keys if key in by_key],
        origin,
    )

    merged: dict[tuple[int, int], dict] = {}

    for item in coarse + refined:
        key = item["key"]
        current = merged.get(key)

        if current is None or item["score"] > current["score"]:
            merged[key] = item

    ranked = sorted(
        merged.values(),
        key=lambda item: (
            -item["videos_agree"],
            -item["score"],
        ),
    )

    candidates = [
        _candidate_payload(item, origin, tile_m)
        for item in ranked
        if item["videos_agree"] >= 2 or item["score"] >= 0.75
    ][:top_k]

    return {
        "status": "ok" if candidates else "no_consensus",
        "reason": (
            None
            if candidates
            else "совпадение есть, но его подтвердило меньше двух видео"
        ),
        "tiles_checked": len(tiles),
        "tiles_refined": len(refined),
        "candidates": candidates,
    }


def _coarse_pass(
    sketches: list[Sketch],
    tiles: list[TileCandidate],
    origin: tuple[float, float],
) -> list[dict]:
    """Грубое сопоставление на пониженном разрешении."""

    results: dict[tuple[int, int], dict] = {}

    for tile in tiles:
        raster = rasterize_layers(
            tile.layers,
            origin=origin,
            bbox=tile.bbox,
            resolution_m=COARSE_RESOLUTION_M,
        )

        for video_index, sketch in enumerate(sketches):
            match = match_sketch(
                sketch,
                raster,
                angles=COARSE_ANGLES,
                step_m=COARSE_RESOLUTION_M * 2,
            )

            if match is None or match.coverage < MIN_COVERAGE:
                continue

            entry = results.setdefault(tile.key, {
                "key": tile.key,
                "score": 0.0,
                "videos": {},
                "matches": [],
            })

            entry["videos"][video_index] = match
            entry["score"] += match.score
            entry["matches"].append(match)

    for entry in results.values():
        entry["videos_agree"] = len(entry["videos"])
        entry["score"] = entry["score"] / max(len(entry["videos"]), 1)

    return list(results.values())


def _fine_pass(
    sketches: list[Sketch],
    tiles: list[TileCandidate],
    origin: tuple[float, float],
) -> list[dict]:
    """Уточнение лучших тайлов на полном разрешении."""

    results: list[dict] = []

    for tile in tiles:
        raster = rasterize_layers(
            tile.layers,
            origin=origin,
            bbox=tile.bbox,
            resolution_m=FINE_RESOLUTION_M,
        )

        entry = {
            "key": tile.key,
            "score": 0.0,
            "videos": {},
            "matches": [],
        }

        for video_index, sketch in enumerate(sketches):
            match = match_sketch(
                sketch,
                raster,
                angles=_fine_angles(),
                step_m=FINE_RESOLUTION_M,
            )

            if match is None or match.coverage < MIN_COVERAGE:
                continue

            entry["videos"][video_index] = match
            entry["score"] += match.score
            entry["matches"].append(match)

        if entry["matches"]:
            entry["videos_agree"] = len(entry["videos"])
            entry["score"] = entry["score"] / len(entry["videos"])
            results.append(entry)

    return results


def _candidate_payload(
    item: dict,
    origin: tuple[float, float],
    tile_m: float,
) -> dict:
    """Кандидат-тайл в формате отчёта."""

    key = item["key"]
    bbox = (
        key[0] * tile_m,
        key[1] * tile_m,
        (key[0] + 1) * tile_m,
        (key[1] + 1) * tile_m,
    )
    center = (
        (bbox[0] + bbox[2]) / 2.0,
        (bbox[1] + bbox[3]) / 2.0,
    )
    lon, lat = local_to_lonlat(center[0], center[1], origin)

    per_video = []
    point: tuple[float, float] | None = None

    for video_index, match in sorted(item["videos"].items()):
        per_video.append({
            "video": video_index,
            **match.as_dict(),
        })

        if point is None:
            point = _match_point(match, item, tile_m)

    if point is None:
        point = center

    point_lon, point_lat = local_to_lonlat(point[0], point[1], origin)

    return {
        "tile_xy": list(key),
        "tile_m": tile_m,
        "center": [round(lat, 6), round(lon, 6)],
        "point": [round(point_lat, 6), round(point_lon, 6)],
        "bbox": [
            round(value, 6)
            for value in _bbox_lonlat(bbox, origin)
        ],
        "videos_agree": int(item["videos_agree"]),
        "score": round(float(item["score"]), 3),
        "per_video": per_video,
        "source": "bev_match",
    }


def _match_point(
    match: MatchResult,
    item: dict,
    tile_m: float,
) -> tuple[float, float]:
    """Точка скетча после сдвига — в локальных метрах тайла."""

    key = item["key"]
    center = (
        (key[0] + 0.5) * tile_m,
        (key[1] + 0.5) * tile_m,
    )

    return (
        center[0] + match.shift_m[0],
        center[1] + match.shift_m[1],
    )


def _bbox_lonlat(
    bbox: tuple[float, float, float, float],
    origin: tuple[float, float],
) -> tuple[float, float, float, float]:
    """bbox в метрах → (min_lon, min_lat, max_lon, max_lat)."""

    min_lon, min_lat = local_to_lonlat(bbox[0], bbox[1], origin)
    max_lon, max_lat = local_to_lonlat(bbox[2], bbox[3], origin)

    return min_lon, min_lat, max_lon, max_lat


def _lines_length(
    lines: list[list[tuple[float, float]]],
    origin: tuple[float, float],
) -> float:
    """Суммарная длина линий в метрах."""

    total = 0.0

    for line in lines:
        points = [lonlat_to_local(lon, lat, origin) for lon, lat in line]

        for first, second in zip(points, points[1:]):
            total += math.hypot(
                second[0] - first[0],
                second[1] - first[1],
            )

    return total


def _fine_angles() -> tuple[float, ...]:
    start = -FINE_SPAN_DEG
    count = int(round(2 * FINE_SPAN_DEG / FINE_STEP_DEG)) + 1

    return tuple(
        (start + index * FINE_STEP_DEG) % 360.0
        for index in range(count)
    )


__all__ = [
    "COARSE_RESOLUTION_M",
    "FINE_RESOLUTION_M",
    "MIN_COVERAGE",
    "TileCandidate",
    "locate",
    "preselect_tiles",
]
