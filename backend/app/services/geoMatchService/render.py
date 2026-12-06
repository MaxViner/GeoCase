"""Визуализация BEV-скетча: маска для слайда и наложение на OSM.

Два продукта:

- ``render_bev_mask_png`` — чистая BEV-маска на тёмном фоне: белые
  линии дорог, белые полигоны зданий. Именно так маска выглядит на
  слайде и сопоставляется глазом с картой.
- ``render_sketch_png`` — та же геометрия поверх OSM-слоёв в окне
  заданного радиуса.

Скетч живёт в своих локальных метрах (старт = 0,0). Окно карты
подстраивается под габарит скетча, а не берётся фиксированным:
иначе скетч в 30 м превращается в точку на окне в 60 км.
"""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

from app.services.geoMatchService.osm import lonlat_to_local
from app.services.geoMatchService.sketch import Sketch


CANVAS = 1100
MARGIN = 50

# Палитра OSM-слоёв (BGR).
COLORS = {
    "road": (70, 70, 70),
    "river": (200, 140, 40),
    "forest": (60, 140, 60),
    "field": (150, 190, 120),
    "water": (200, 160, 60),
    "building": (90, 90, 90),
}

# Цвета BEV-маски: тёмный фон, белая геометрия.
MASK_BG = (18, 16, 14)
MASK_ROAD = (240, 240, 240)
MASK_BUILDING = (255, 255, 255)
MASK_AREA = (70, 70, 70)
MASK_ANCHOR = (60, 200, 255)

SKETCH_COLOR = (30, 30, 220)
ANCHOR_COLOR = (220, 60, 30)


def _sketch_extent(
    sketch: Sketch,
    min_radius_m: float = 25.0,
) -> tuple[float, float, float, float, float]:
    """Габарит скетча → (cx, cy, half_w, half_h, radius_m).

    Окно всегда квадратное: радиус — половина большей стороны с
    запасом 25%. Минимум ограничен, чтобы одинокая точка не
    раздувала масштаб до сантиметров.
    """

    bbox = sketch.bbox()

    if bbox is None:
        return 0.0, 0.0, min_radius_m, min_radius_m, min_radius_m

    x1, y1, x2, y2 = bbox
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    half_w = max((x2 - x1) / 2.0, min_radius_m)
    half_h = max((y2 - y1) / 2.0, min_radius_m)
    radius = max(half_w, half_h) * 1.25

    return cx, cy, half_w, half_h, radius


def render_bev_mask_png(
    output_path: str | Path,
    sketch: Sketch,
    canvas: int = CANVAS,
    with_scale_bar: bool = True,
) -> Path:
    """Чистая BEV-маска: тёмный фон, белая геометрия.

    Это вид «BEV-маска (форма дороги)» и «BEV-маска (группа
    зданий)» со слайда: дороги — линии, здания — белые пятна.
    """

    image = np.full((canvas, canvas, 3), MASK_BG, dtype=np.uint8)
    cx, cy, _, _, radius = _sketch_extent(sketch)
    scale = (canvas - 2 * MARGIN) / (2.0 * radius)
    center = canvas / 2.0

    def to_pixel(x_m: float, y_m: float) -> tuple[int, int]:
        return (
            int(round(center + (x_m - cx) * scale)),
            int(round(center - (y_m - cy) * scale)),
        )

    # Площадные объекты: здания — белые, природные — тёмно-серые.
    for polygon in sketch.polygons:
        points = [to_pixel(x, y) for x, y in polygon.points]

        if len(points) < 3:
            continue

        if polygon.kind == "building":
            cv2.fillPoly(
                image,
                [np.asarray(points, dtype=np.int32)],
                MASK_BUILDING,
                lineType=cv2.LINE_AA,
            )
        else:
            cv2.fillPoly(
                image,
                [np.asarray(points, dtype=np.int32)],
                MASK_AREA,
                lineType=cv2.LINE_AA,
            )

    # Дороги и реки — линии.
    for line in sketch.polylines:
        points = [to_pixel(x, y) for x, y in line.points]

        if len(points) < 2:
            continue

        thickness = 3 if line.kind == "road" else 2
        cv2.polylines(
            image,
            [np.asarray(points, dtype=np.int32)],
            False,
            MASK_ROAD,
            thickness,
            lineType=cv2.LINE_AA,
        )

    for mark in sketch.points:
        cv2.circle(
            image,
            to_pixel(mark.x, mark.y),
            4,
            MASK_ANCHOR,
            thickness=-1,
            lineType=cv2.LINE_AA,
        )

    if with_scale_bar:
        _draw_scale_bar(image, scale, canvas)

    cv2.putText(
        image,
        "BEV mask: roads (white lines), buildings (white polygons)",
        (MARGIN, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (200, 200, 200),
        1,
        cv2.LINE_AA,
    )

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output), image)

    return output


def _draw_scale_bar(image: np.ndarray, scale: float, canvas: int) -> None:
    """Линейка в метрах внизу кадра."""

    if scale <= 0:
        return

    target_px = 160.0
    meters = target_px / scale

    # Округление до «красивых» чисел: 1/2/5 × 10^n.
    magnitude = 10 ** math.floor(math.log10(max(meters, 1e-6)))
    for factor in (1, 2, 5, 10):
        candidate = magnitude * factor

        if candidate >= meters * 0.75:
            meters = candidate
            break

    length_px = int(round(meters * scale))
    y = canvas - 30
    x2 = canvas - MARGIN
    x1 = x2 - length_px

    cv2.line(image, (x1, y), (x2, y), (220, 220, 220), 2, cv2.LINE_AA)
    cv2.line(image, (x1, y - 5), (x1, y + 5), (220, 220, 220), 2, cv2.LINE_AA)
    cv2.line(image, (x2, y - 5), (x2, y + 5), (220, 220, 220), 2, cv2.LINE_AA)

    label = f"{meters:g} m"
    cv2.putText(
        image,
        label,
        (x1, y - 12),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (220, 220, 220),
        1,
        cv2.LINE_AA,
    )


def render_sketch_png(
    output_path: str | Path,
    sketch: Sketch,
    layers: dict,
    origin: tuple[float, float],
    radius_km: float | None = None,
    canvas: int = CANVAS,
) -> Path:
    """Нарисовать OSM-окно и скетч в одном масштабе.

    radius_km=None — окно подстраивается под габарит скетча.
    """

    image = np.full((canvas, canvas, 3), 255, dtype=np.uint8)

    sketch_cx, sketch_cy, _, _, auto_radius_m = _sketch_extent(sketch)

    if radius_km is None:
        radius_m = auto_radius_m
    else:
        radius_m = max(float(radius_km), 0.01) * 1000.0

    scale = (canvas - 2 * MARGIN) / (2.0 * radius_m)
    center = canvas / 2.0

    def to_pixel(x_m: float, y_m: float) -> tuple[int, int]:
        return (
            int(round(center + (x_m - sketch_cx) * scale)),
            int(round(center - (y_m - sketch_cy) * scale)),
        )

    for kind, lines in (layers or {}).items():
        color = COLORS.get(kind)

        if color is None:
            continue

        for line in lines:
            points = [
                to_pixel(*lonlat_to_local(lon, lat, origin))
                for lon, lat in line
            ]

            if len(points) >= 2:
                cv2.polylines(
                    image,
                    [np.asarray(points, dtype=np.int32)],
                    False,
                    color,
                    1,
                    lineType=cv2.LINE_AA,
                )

    for polygon in sketch.polygons:
        points = [to_pixel(x, y) for x, y in polygon.points]

        if len(points) >= 3:
            cv2.fillPoly(
                image,
                [np.asarray(points, dtype=np.int32)],
                (60, 60, 60) if polygon.kind == "building" else (200, 220, 200),
                lineType=cv2.LINE_AA,
            )

    for line in sketch.polylines:
        points = [to_pixel(point[0], point[1]) for point in line.points]

        if len(points) >= 2:
            cv2.polylines(
                image,
                [np.asarray(points, dtype=np.int32)],
                False,
                SKETCH_COLOR,
                2,
                lineType=cv2.LINE_AA,
            )

    for mark in sketch.points:
        cv2.circle(
            image,
            to_pixel(mark.x, mark.y),
            4,
            ANCHOR_COLOR,
            thickness=-1,
            lineType=cv2.LINE_AA,
        )

    cv2.putText(
        image,
        f"BEV sketch (blue) over OSM, {radius_m / 1000.0:g} km window",
        (MARGIN, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (40, 40, 40),
        1,
        cv2.LINE_AA,
    )

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output), image)

    return output


__all__ = [
    "render_bev_mask_png",
    "render_sketch_png",
]
