"""Сопоставление BEV-скетча с векторной картой OSM.

Схема coarse-to-fine:
1. грубый перебор углов (15°) и FFT-корреляция скетча с картой
   расстояний (EDT) — находит район и ориентацию;
2. уточнение угла вокруг лучшего (3°);
3. покрытие: доля точек скетча, лежащих не дальше допуска от
   дороги/реки; среднее расстояние — мера качества.

FFT обязательна: короткий скетч при грубой сетке 50 м проваливается
между узлами, а корреляция сразу даёт все сдвиги.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from app.services.geoMatchService.osm import lonlat_to_local
from app.services.geoMatchService.sketch import Sketch


DEFAULT_RESOLUTION_M = 5.0
DEFAULT_ANGLES = tuple(range(0, 360, 15))
FINE_STEP_DEG = 3.0
FINE_SPAN_DEG = 12.0
LINE_THICKNESS_PX = 2
COVERAGE_TOLERANCE_M = 15.0


@dataclass
class MapRaster:
    """Растр тайла: расстояния до дорог/рек и маски угодий."""

    bbox: tuple[float, float, float, float]
    resolution_m: float
    cost: np.ndarray
    road_edt: np.ndarray
    water_edt: np.ndarray
    forest: np.ndarray
    field: np.ndarray


@dataclass
class MatchResult:
    """Результат сопоставления одного скетча с одним тайлом."""

    angle_deg: float
    shift_m: tuple[float, float]
    coverage: float
    mean_distance_m: float
    score: float
    points: int

    def as_dict(self) -> dict:
        return {
            "angle_deg": round(self.angle_deg, 1),
            "shift_m": [
                round(self.shift_m[0], 1),
                round(self.shift_m[1], 1),
            ],
            "coverage": round(self.coverage, 3),
            "mean_distance_m": round(self.mean_distance_m, 1),
            "score": round(self.score, 3),
            "points": self.points,
        }


def rasterize_layers(
    layers: dict,
    origin: tuple[float, float],
    bbox: tuple[float, float, float, float],
    resolution_m: float = DEFAULT_RESOLUTION_M,
) -> MapRaster:
    """Нарисовать дороги, реки и угодья тайла в растр."""

    if resolution_m <= 0:
        raise ValueError("resolution_m должен быть положительным")

    min_x, min_y, max_x, max_y = bbox
    width = max(1, int(math.ceil((max_x - min_x) / resolution_m)))
    height = max(1, int(math.ceil((max_y - min_y) / resolution_m)))

    road = np.zeros((height, width), dtype=np.uint8)
    water = np.zeros((height, width), dtype=np.uint8)
    forest = np.zeros((height, width), dtype=np.uint8)
    field = np.zeros((height, width), dtype=np.uint8)

    for kind, lines in layers.items():
        target = {
            "road": road,
            "river": water,
            "forest": forest,
            "field": field,
            "water": water,
        }.get(kind)

        if target is None:
            continue

        for line in lines:
            pixels = _line_pixels(line, origin, bbox, resolution_m)

            if len(pixels) < 2:
                continue

            if kind in {"forest", "field", "water"} and len(pixels) >= 3:
                cv2.fillPoly(target, [pixels], 1)
            else:
                cv2.polylines(
                    target,
                    [pixels],
                    False,
                    1,
                    thickness=LINE_THICKNESS_PX,
                )

    road_edt = _edt_m(road, resolution_m)
    water_edt = _edt_m(water, resolution_m)

    # Река — почти такая же сильная линия, как дорога, но чуть мягче:
    # водотоки в OSM полнее, однако на местности река может быть
    # скрыта лесом. Стоимость — расстояние до ближайшей из двух.
    cost = np.minimum(road_edt, water_edt + 10.0)

    return MapRaster(
        bbox=bbox,
        resolution_m=float(resolution_m),
        cost=cost.astype(np.float32),
        road_edt=road_edt,
        water_edt=water_edt,
        forest=forest,
        field=field,
    )


def rasterize_sketch(
    sketch: Sketch,
    bbox: tuple[float, float, float, float],
    resolution_m: float,
    angle_deg: float = 0.0,
    shift_m: tuple[float, float] = (0.0, 0.0),
    step_m: float = 5.0,
) -> np.ndarray:
    """Нарисовать скетч в растр тайла с поворотом и сдвигом."""

    min_x, min_y, max_x, max_y = bbox
    width = max(1, int(math.ceil((max_x - min_x) / resolution_m)))
    height = max(1, int(math.ceil((max_y - min_y) / resolution_m)))

    canvas = np.zeros((height, width), dtype=np.uint8)
    center = _sketch_center(sketch)
    drawn: list[tuple[int, int]] = []

    for line in sketch.polylines:
        points = line.resample(step_m)
        pixels = [
            _to_pixel(point, bbox, resolution_m, center, angle_deg, shift_m)
            for point in points
        ]
        pixels = [point for point in pixels if point is not None]

        if len(pixels) >= 2:
            cv2.polylines(
                canvas,
                [np.asarray(pixels, dtype=np.int32)],
                False,
                1,
                thickness=LINE_THICKNESS_PX,
            )
            drawn.extend(pixels)

    for mark in sketch.points:
        pixel = _to_pixel(
            (mark.x, mark.y),
            bbox,
            resolution_m,
            center,
            angle_deg,
            shift_m,
        )

        if pixel is not None:
            cv2.circle(canvas, pixel, 2, 1, thickness=-1)
            drawn.append(pixel)

    # Скетч короче пикселя растра — всё равно должен оставить след,
    # иначе корреляция получает пустое ядро и «не видит» кандидата.
    if not canvas.any() and drawn:
        cv2.circle(canvas, drawn[0], 1, 1, thickness=-1)

    return canvas.astype(np.float32)


def match_sketch(
    sketch: Sketch,
    raster: MapRaster,
    angles: tuple[float, ...] = DEFAULT_ANGLES,
    step_m: float = 5.0,
    tolerance_m: float = COVERAGE_TOLERANCE_M,
) -> MatchResult | None:
    """Найти ориентацию и сдвиг скетча на тайле."""

    points = sketch.discretize(step_m=step_m)

    if not points:
        return None

    coarse = _best_angle(sketch, raster, angles, step_m)

    if coarse is None:
        return None

    fine_angles = _fine_angles(coarse[0])

    best = _best_angle(sketch, raster, fine_angles, step_m)

    if best is None:
        return None

    angle, dy, dx = best
    shift = (dx * raster.resolution_m, -dy * raster.resolution_m)

    distances = _point_distances(
        points,
        raster,
        angle,
        shift,
    )

    if distances.size == 0:
        return None

    coverage = float(np.mean(distances <= tolerance_m))
    mean_distance = float(np.mean(distances))
    score = coverage - 0.01 * mean_distance

    return MatchResult(
        # Внутри мы вращаем скетч на angle, чтобы он лёг на карту;
        # в отчёте нужен курс скетча относительно карты.
        angle_deg=(-angle) % 360.0,
        shift_m=shift,
        coverage=coverage,
        mean_distance_m=mean_distance,
        score=score,
        points=int(distances.size),
    )


def _best_angle(
    sketch: Sketch,
    raster: MapRaster,
    angles: tuple[float, ...],
    step_m: float,
) -> tuple[float, int, int] | None:
    """Лучший угол и сдвиг по FFT-корреляции."""

    best: tuple[float, int, int] | None = None
    best_cost = math.inf

    for angle in angles:
        kernel = rasterize_sketch(
            sketch,
            raster.bbox,
            raster.resolution_m,
            angle_deg=angle,
            step_m=step_m,
        )

        weight = float(kernel.sum())

        if weight <= 0:
            continue

        correlation, center_y, center_x = _fft_correlate(
            raster.cost,
            kernel,
        )

        index = int(np.argmin(correlation))
        iy, ix = np.unravel_index(index, correlation.shape)
        value = float(correlation[iy, ix])

        if value < best_cost:
            best_cost = value
            best = (
                float(angle),
                int(iy - center_y),
                int(ix - center_x),
            )

    return best


def _fft_correlate(
    cost: np.ndarray,
    kernel: np.ndarray,
) -> tuple[np.ndarray, int, int]:
    """Нормированная FFT-корреляция: среднее cost под ядром.

    Без нормировки минимум уходит на край изображения: там ядро
    почти не перекрывается с картой, и сумма расстояний случайно
    мала. Поэтому корреляция делится на перекрытие, а сдвиги с
    неполным перекрытием помечаются +inf.
    """

    height, width = cost.shape
    pad_h = cv2.getOptimalDFTSize(2 * height)
    pad_w = cv2.getOptimalDFTSize(2 * width)

    cost_pad = np.zeros((pad_h, pad_w), dtype=np.float32)
    kernel_pad = np.zeros((pad_h, pad_w), dtype=np.float32)
    ones_pad = np.zeros((pad_h, pad_w), dtype=np.float32)

    cost_pad[:height, :width] = cost
    kernel_pad[:height, :width] = kernel
    ones_pad[:height, :width] = 1.0

    kernel_fft = np.fft.rfft2(kernel_pad)

    correlation = np.fft.irfft2(
        np.fft.rfft2(cost_pad) * np.conj(kernel_fft),
        s=(pad_h, pad_w),
    )
    overlap = np.fft.irfft2(
        np.fft.rfft2(ones_pad) * np.conj(kernel_fft),
        s=(pad_h, pad_w),
    )

    correlation = np.fft.fftshift(correlation).astype(np.float32)
    overlap = np.fft.fftshift(overlap).astype(np.float32)

    weight = float(kernel.sum())
    valid = overlap >= weight - 1e-3
    normalized = np.full(correlation.shape, np.inf, dtype=np.float32)
    normalized[valid] = (
        correlation[valid]
        / np.maximum(overlap[valid], 1e-6)
    )

    return normalized, pad_h // 2, pad_w // 2


def _point_distances(
    points: list[tuple[float, float]],
    raster: MapRaster,
    angle_deg: float,
    shift_m: tuple[float, float],
) -> np.ndarray:
    """Расстояния от точек скетча до ближайшей дороги/реки."""

    height, width = raster.cost.shape
    min_x, min_y, max_x, max_y = raster.bbox
    center = _points_center(points)
    angle = math.radians(angle_deg)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)

    values: list[float] = []

    for x, y in points:
        local_x = x - center[0]
        local_y = y - center[1]

        world_x = (
            center[0]
            + local_x * cos_a
            - local_y * sin_a
            + shift_m[0]
        )
        world_y = (
            center[1]
            + local_x * sin_a
            + local_y * cos_a
            + shift_m[1]
        )

        px = int(round((world_x - min_x) / raster.resolution_m))
        py = int(round((max_y - world_y) / raster.resolution_m))

        if 0 <= px < width and 0 <= py < height:
            values.append(float(raster.cost[py, px]))

    return np.asarray(values, dtype=float)


def _to_pixel(
    point: tuple[float, float],
    bbox: tuple[float, float, float, float],
    resolution_m: float,
    center: tuple[float, float],
    angle_deg: float,
    shift_m: tuple[float, float],
) -> tuple[int, int] | None:
    min_x, min_y, max_x, max_y = bbox
    angle = math.radians(angle_deg)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)

    local_x = point[0] - center[0]
    local_y = point[1] - center[1]

    world_x = center[0] + local_x * cos_a - local_y * sin_a + shift_m[0]
    world_y = center[1] + local_x * sin_a + local_y * cos_a + shift_m[1]

    px = int(round((world_x - min_x) / resolution_m))
    py = int(round((max_y - world_y) / resolution_m))

    width = max(1, int(math.ceil((max_x - min_x) / resolution_m)))
    height = max(1, int(math.ceil((max_y - min_y) / resolution_m)))

    # Линия ровно по границе тайла должна попадать в оба соседних
    # тайла, иначе дорога вдоль края исчезает из растра.
    if -1 <= px <= width and -1 <= py <= height:
        return (
            min(width - 1, max(0, px)),
            min(height - 1, max(0, py)),
        )

    return None


def _line_pixels(
    line: list[tuple[float, float]],
    origin: tuple[float, float],
    bbox: tuple[float, float, float, float],
    resolution_m: float,
) -> np.ndarray:
    """lon/lat линия → пиксели растра."""

    min_x, min_y, max_x, max_y = bbox
    width = max(1, int(math.ceil((max_x - min_x) / resolution_m)))
    height = max(1, int(math.ceil((max_y - min_y) / resolution_m)))

    pixels: list[tuple[int, int]] = []

    for lon, lat in line:
        x, y = lonlat_to_local(lon, lat, origin)
        px = int(round((x - min_x) / resolution_m))
        py = int(round((max_y - y) / resolution_m))

        if -1 <= px <= width and -1 <= py <= height:
            pixels.append((
                min(width - 1, max(0, px)),
                min(height - 1, max(0, py)),
            ))

    return np.asarray(pixels, dtype=np.int32)


def _edt_m(mask: np.ndarray, resolution_m: float) -> np.ndarray:
    """Расстояние до ближайшего пикселя маски в метрах."""

    if not mask.any():
        return np.full(mask.shape, 1e6, dtype=np.float32)

    inverse = (1 - mask).astype(np.uint8)
    distance = cv2.distanceTransform(
        inverse,
        cv2.DIST_L2,
        5,
    )

    return (distance * resolution_m).astype(np.float32)


def _sketch_center(sketch: Sketch) -> tuple[float, float]:
    bbox = sketch.bbox()

    if bbox is None:
        return 0.0, 0.0

    return (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0


def _points_center(points: list[tuple[float, float]]) -> tuple[float, float]:
    if not points:
        return 0.0, 0.0

    return (
        sum(point[0] for point in points) / len(points),
        sum(point[1] for point in points) / len(points),
    )


def _fine_angles(angle: float) -> tuple[float, ...]:
    start = angle - FINE_SPAN_DEG
    count = int(round(2 * FINE_SPAN_DEG / FINE_STEP_DEG)) + 1

    return tuple(
        (start + index * FINE_STEP_DEG) % 360.0
        for index in range(count)
    )


__all__ = [
    "COVERAGE_TOLERANCE_M",
    "DEFAULT_ANGLES",
    "DEFAULT_RESOLUTION_M",
    "MapRaster",
    "MatchResult",
    "match_sketch",
    "rasterize_layers",
    "rasterize_sketch",
]
