"""Проекция кадра на плоскость земли и сборка BEV-скетча.

Камера смартфона на высоте ~1.5 м смотрит вперёд с наклоном
pitch. Пиксель (u, v) переводится в точку на плоскости земли,
затем поворачивается на курс камеры и сдвигается на одометрию.
Так маски дорог, рек и леса превращаются в локальные метры.

Допущения v1:
- земля плоская (для Тверской области перепады < 30 м);
- высота камеры известна (1.4–1.6 м при ходьбе);
- pitch либо задан, либо оценивается по маске неба;
- одометрия v1 — накопленный путь 1.4 м/с, курс — вдоль дороги.

Модуль намеренно не знает о моделях сегментации: на вход приходят
уже готовые контуры масок в пикселях.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from app.services.geoMatchService.sketch import (
    LandPoly,
    PointMark,
    Polyline,
    Sketch,
)


# Классы, у которых берём центральную линию, а не полигон.
LINE_KINDS = {
    "road",
    "path",
    "bridge",
    "river",
    "stream",
    "waterway",
}

# Классы, которые переносим как площадные объекты.
AREA_KINDS = {
    "forest",
    "wood",
    "field",
    "farmland",
    "meadow",
    "water",
    "lake",
    # Здания: основание фасада/фундамент → полигон на земле.
    "building",
}

# Ниже горизонта луч не пересекает землю.
MIN_FORWARD_M = 0.5
MAX_FORWARD_M = 2000.0


@dataclass(frozen=True)
class Camera:
    """Параметры камеры одного кадра."""

    width: int = 1920
    height: int = 1080
    fov_deg: float = 60.0
    height_m: float = 1.5
    pitch_deg: float = 0.0

    @property
    def focal_px(self) -> float:
        return (self.width / 2.0) / math.tan(
            math.radians(self.fov_deg) / 2.0
        )

    @property
    def cx(self) -> float:
        return (self.width - 1) / 2.0

    @property
    def cy(self) -> float:
        return (self.height - 1) / 2.0


def pixel_to_ground(
    u: float,
    v: float,
    camera: Camera,
) -> tuple[float, float] | None:
    """Пиксель кадра → точка на земле в осях камеры (X вправо, Y вперёд).

    Возвращает None, если луч уходит выше горизонта или почти
    параллелен земле.
    """

    x = (float(u) - camera.cx) / camera.focal_px
    y = (float(v) - camera.cy) / camera.focal_px
    z = 1.0

    pitch = math.radians(camera.pitch_deg)
    cos_p = math.cos(pitch)
    sin_p = math.sin(pitch)

    # Наклон камеры вниз: ось Y кадра уходит вниз, Z — вперёд.
    y_world = y * cos_p + z * sin_p
    z_world = -y * sin_p + z * cos_p

    if y_world <= 1e-6:
        return None

    distance = camera.height_m / y_world

    if not MIN_FORWARD_M <= distance <= MAX_FORWARD_M:
        return None

    return x * distance, z_world * distance


def ground_to_pixel(
    x: float,
    y: float,
    camera: Camera,
) -> tuple[float, float] | None:
    """Точка на земле в осях камеры → пиксель кадра."""

    pitch = math.radians(camera.pitch_deg)
    cos_p = math.cos(pitch)
    sin_p = math.sin(pitch)

    # Вектор из камеры в точку: (x, height, y).
    height = camera.height_m

    y_camera = height * cos_p - float(y) * sin_p
    z_camera = height * sin_p + float(y) * cos_p

    if abs(z_camera) <= 1e-9:
        return None

    u = camera.cx + camera.focal_px * float(x) / z_camera
    v = camera.cy + camera.focal_px * y_camera / z_camera

    return u, v


def pitch_from_sky(mask: np.ndarray, camera: Camera) -> float:
    """Оценить наклон камеры по нижней границе маски неба.

    Маска неба — булев массив кадра. Истинный горизонт — самая
    низкая точка неба, но отдельные просветы между ветками дают
    выбросы. Поэтому берём не медиану (она смещается вверх из-за
    деревьев), а верхний процентиль нижней границы неба.
    """

    array = np.asarray(mask, dtype=bool)

    if array.ndim != 2 or not array.any():
        return float(camera.pitch_deg)

    height = array.shape[0]
    horizon_values: list[float] = []

    for column in range(array.shape[1]):
        rows = np.flatnonzero(array[:, column])

        if rows.size:
            horizon_values.append(float(rows[-1]))

    if len(horizon_values) < 8:
        return float(camera.pitch_deg)

    # Небо занимает слишком мало кадра: граница — это ветки, не горизонт.
    if array.mean() < 0.02:
        return float(camera.pitch_deg)

    horizon = float(np.percentile(horizon_values, 85))
    horizon = max(0.0, min(float(height - 1), horizon))

    pitch = math.degrees(math.atan2(
        camera.cy - horizon,
        camera.focal_px,
    ))

    return max(-15.0, min(45.0, pitch))


def world_from_pixel(
    u: float,
    v: float,
    camera: Camera,
    pos: tuple[float, float] = (0.0, 0.0),
    yaw_deg: float = 0.0,
) -> tuple[float, float] | None:
    """Пиксель кадра → локальные метры (X — восток, Y — север)."""

    ground = pixel_to_ground(u, v, camera)

    if ground is None:
        return None

    local_x, local_forward = ground
    yaw = math.radians(yaw_deg)
    cos_y = math.cos(yaw)
    sin_y = math.sin(yaw)

    world_x = pos[0] + local_x * cos_y + local_forward * sin_y
    world_y = pos[1] - local_x * sin_y + local_forward * cos_y

    return world_x, world_y


def build_sketch(
    frames: list[dict],
    camera: Camera | None = None,
    step_m: float = 5.0,
) -> Sketch:
    """Собрать скетч по кадрам с масками и детекциями.

    Каждый кадр — словарь:
        masks: {класс: [контур, ...]}, контур — [[u, v], ...];
        detections: [{cls|label, bbox: [x1, y1, x2, y2], conf}];
        pos: [x, y] — накопленная одометрия;
        yaw_deg: курс камеры;
        pitch_deg: наклон или None;
        img_w, img_h, fov_deg.

    Пустые маски и NaN-проекции не роняют сборку: такие точки
    просто не попадают в скетч.
    """

    base = camera or Camera()
    sketch = Sketch()

    for frame in frames:
        frame_camera = _frame_camera(frame, base)
        pos = _pos(frame)
        yaw = float(frame.get("yaw_deg") or 0.0)

        masks = frame.get("masks") or {}

        for kind, contours in masks.items():
            normalized = _normalize_kind(kind)

            for contour in contours or []:
                points = _project_contour(
                    contour,
                    frame_camera,
                    pos,
                    yaw,
                )

                if len(points) < 2:
                    continue

                if normalized in AREA_KINDS:
                    if len(points) >= 3:
                        sketch.polygons.append(LandPoly(
                            points=points,
                            kind=normalized,
                        ))
                    continue

                if normalized in LINE_KINDS:
                    line = _project_centerline(
                        contour,
                        frame_camera,
                        pos,
                        yaw,
                    )

                    if len(line) >= 2:
                        sketch.polylines.append(Polyline(
                            points=line,
                            kind=normalized,
                        ))

        for detection in frame.get("detections") or []:
            anchor = _detection_anchor(
                detection,
                frame_camera,
                pos,
                yaw,
            )

            if anchor is not None:
                sketch.points.append(anchor)

        # Готовые линии в пикселях (поперечная дорога из Hough):
        # их не нужно превращать в центральную линию по строкам.
        for kind, lines in (frame.get("lines") or {}).items():
            normalized = _normalize_kind(kind)

            for line in lines or []:
                points = _project_contour(
                    line,
                    frame_camera,
                    pos,
                    yaw,
                )

                if len(points) >= 2:
                    sketch.polylines.append(Polyline(
                        points=points,
                        kind=normalized,
                    ))

    sketch.polylines = [
        line
        for line in sketch.polylines
        if line.length_m() >= 0.5
    ]

    return sketch


def _frame_camera(frame: dict, base: Camera) -> Camera:
    """Камера кадра: свои размеры, FOV и pitch."""

    width = int(frame.get("img_w") or base.width)
    height = int(frame.get("img_h") or base.height)
    fov = float(frame.get("fov_deg") or base.fov_deg)

    pitch_value = frame.get("pitch_deg")
    pitch = (
        float(pitch_value)
        if pitch_value is not None
        else float(base.pitch_deg)
    )

    camera = replace(
        base,
        width=max(2, width),
        height=max(2, height),
        fov_deg=60.0 if not 10.0 <= fov <= 150.0 else fov,
        pitch_deg=pitch,
    )

    sky = (frame.get("masks") or {}).get("sky")

    if pitch_value is None and sky:
        mask = _mask_from_contours(sky, camera)

        if mask is not None:
            camera = replace(
                camera,
                pitch_deg=pitch_from_sky(mask, camera),
            )

    return camera


def _mask_from_contours(
    contours: list,
    camera: Camera,
) -> np.ndarray | None:
    """Залить контуры неба в маску кадра."""

    if not contours:
        return None

    mask = np.zeros((camera.height, camera.width), dtype=np.uint8)

    for contour in contours:
        points = _int_points(contour)

        if points is None or len(points) < 3:
            continue

        import cv2

        cv2.fillPoly(mask, [points], 1)

    return mask.astype(bool)


def _int_points(contour) -> np.ndarray | None:
    try:
        array = np.asarray(contour, dtype=float)
    except (TypeError, ValueError):
        return None

    if array.ndim != 2 or array.shape[1] < 2 or len(array) < 1:
        return None

    if not np.isfinite(array[:, :2]).all():
        return None

    return np.round(array[:, :2]).astype(np.int32)


def _project_contour(
    contour,
    camera: Camera,
    pos: tuple[float, float],
    yaw: float,
) -> list[tuple[float, float]]:
    """Спроецировать контур на землю, отбросив точки выше горизонта."""

    try:
        array = np.asarray(contour, dtype=float)
    except (TypeError, ValueError):
        return []

    if array.ndim != 2 or array.shape[1] < 2:
        return []

    points: list[tuple[float, float]] = []

    for u, v in array[:, :2]:
        if not (math.isfinite(float(u)) and math.isfinite(float(v))):
            continue

        world = world_from_pixel(float(u), float(v), camera, pos, yaw)

        if world is None:
            continue

        points.append(world)

    return points


def _project_centerline(
    contour,
    camera: Camera,
    pos: tuple[float, float],
    yaw: float,
) -> list[tuple[float, float]]:
    """Центральная линия по контуру дороги.

    Для каждой строки кадра берём среднее U между левой и правой
    границей контура. В BEV это даёт продольную ось дороги.
    """

    try:
        array = np.asarray(contour, dtype=float)
    except (TypeError, ValueError):
        return []

    if array.ndim != 2 or array.shape[1] < 2:
        return []

    rows: dict[int, list[float]] = {}

    for u, v in array[:, :2]:
        if not (math.isfinite(float(u)) and math.isfinite(float(v))):
            continue

        rows.setdefault(int(round(float(v))), []).append(float(u))

    result: list[tuple[float, float]] = []

    for row in sorted(rows):
        center_u = sum(rows[row]) / len(rows[row])
        world = world_from_pixel(center_u, float(row), camera, pos, yaw)

        if world is not None:
            result.append(world)

    return result


def _detection_anchor(
    detection: dict,
    camera: Camera,
    pos: tuple[float, float],
    yaw: float,
) -> PointMark | None:
    """Нижний центр bbox → точка касания с землёй."""

    bbox = detection.get("bbox")

    if not bbox or len(bbox) != 4:
        return None

    try:
        x1, _, x2, y2 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return None

    if not all(math.isfinite(value) for value in (x1, x2, y2)):
        return None

    if x2 <= x1:
        return None

    world = world_from_pixel(
        (x1 + x2) / 2.0,
        y2,
        camera,
        pos,
        yaw,
    )

    if world is None:
        return None

    return PointMark(
        x=world[0],
        y=world[1],
        kind=str(detection.get("cls") or detection.get("label") or "anchor"),
        label=detection.get("label_ru") or detection.get("label"),
        confidence=float(detection.get("conf") or 1.0),
    )


def _normalize_kind(kind: str) -> str:
    value = str(kind or "").strip().lower()

    return {
        "wood": "forest",
        "farmland": "field",
        "meadow": "field",
        "stream": "river",
        "waterway": "river",
        "lake": "water",
    }.get(value, value)


def _pos(frame: dict) -> tuple[float, float]:
    value = frame.get("pos")

    if not value or len(value) < 2:
        return 0.0, 0.0

    try:
        return float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return 0.0, 0.0


__all__ = [
    "Camera",
    "build_sketch",
    "ground_to_pixel",
    "pitch_from_sky",
    "pixel_to_ground",
    "world_from_pixel",
]
