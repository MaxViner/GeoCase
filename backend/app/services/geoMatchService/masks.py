"""Маски кадров для BEV: сохранение, чтение и запасной путь.

Основной источник геометрии — пиксельные маски SegFormer, которые
visual_analysis сохраняет в runs/<run_id>/masks/. Маски хранятся в
уменьшенном разрешении (длинная сторона ≤ 320 px): для BEV этого
достаточно, а диск не забивается.

Если масок нет (старое задание, модель недоступна), используется
честный fallback:
- bbox объектов SegFormer (objects) → прямоугольные контуры;
- полигоны гео-улик SAM2 (geo_clues) → контуры зданий и воды;
- эпизоды дороги (road) → линии, если есть пиксельные точки.

Fallback помечается в отчёте, чтобы результат не выглядел как
полноценный BEV.
"""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

from app.storage import StorageService


MASKS_DIR = "masks"
MASK_MAX_SIDE = 320

# Классы SegFormer (ADE20K), которые переносим в BEV.
MASK_LABELS = {
    "road": "road",
    "path": "road",
    "bridge": "road",
    "water": "water",
    "river": "river",
    "lake": "water",
    "sea": "water",
    "tree": "forest",
    "grass": "field",
    "field": "field",
    "earth": "field",
    "sky": "sky",
    # Здания — вторая опора BEV-скетча: на слайде это белые
    # полигоны-пятна, которые сопоставляются с застройкой карты.
    "building": "building",
    "house": "building",
    "wall": "building",
    "tower": "building",
    "church": "building",
}

# Классы, для которых достаточно bbox: площадные объекты.
FALLBACK_AREA = {
    "tree": "forest",
    "grass": "field",
    "field": "field",
    "water": "water",
    "river": "river",
    "lake": "water",
    "sea": "water",
    "road": "road",
    "path": "road",
    "bridge": "road",
    "building": "building",
    "house": "building",
    "wall": "building",
    "tower": "building",
    "church": "building",
}

# Площадные классы-здания: для них bbox проецируется не целиком
# (верх фасада уходит за горизонт), а полосой у основания.
BUILDING_KINDS = {"building"}


def mask_dir(storage: StorageService) -> Path:
    """Папка масок текущего прогона."""

    path = storage.run_path(MASKS_DIR)
    path.mkdir(parents=True, exist_ok=True)

    return path


def mask_dirs_for_artifact(
    storage: StorageService,
    artifact: str | None,
) -> list[Path]:
    """Где искать маски кадра, в порядке приоритета.

    Маски пишет visual_analysis в свой run рядом с jpg-кадром, а
    geo_match живёт в другом прогоне. Поэтому сначала папка самого
    кадра (runs/<run>/masks), затем run текущей стадии.
    """

    dirs: list[Path] = []

    if artifact:
        try:
            frame_path = storage.resolve(artifact)
        except ValueError:
            frame_path = None

        if frame_path is not None:
            dirs.append(frame_path.parent / MASKS_DIR)

    if storage.has_run:
        dirs.append(storage.run_path(MASKS_DIR))

    seen: set[Path] = set()
    unique: list[Path] = []

    for path in dirs:
        if path not in seen:
            seen.add(path)
            unique.append(path)

    return unique


def save_mask(
    directory: Path,
    artifact: str,
    label: str,
    mask: np.ndarray,
    max_side: int = MASK_MAX_SIDE,
) -> Path:
    """Сохранить бинарную маску класса в PNG."""

    array = np.asarray(mask, dtype=np.uint8)

    if array.ndim != 2 or array.size == 0:
        raise ValueError("маска должна быть двумерной и непустой")

    height, width = array.shape[:2]
    scale = min(1.0, float(max_side) / max(height, width))

    if scale < 1.0:
        array = cv2.resize(
            array,
            (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
            interpolation=cv2.INTER_NEAREST,
        )

    stem = Path(str(artifact)).stem or "frame"
    name = f"{stem}__{_safe_label(label)}.png"
    path = directory / name
    cv2.imwrite(str(path), (array > 0).astype(np.uint8) * 255)

    return path


def load_frame_masks(
    storage: StorageService,
    artifact: str | None,
    max_side: int = MASK_MAX_SIDE,
) -> dict[str, list[list[list[int]]]]:
    """Прочитать маски кадра как контуры по классам.

    Здания берём полосой у основания: вертикальный bbox целиком
    проецируется за горизонт и рассыпается в шум.
    """

    if not artifact:
        return {}

    stem = Path(str(artifact)).stem or "frame"

    masks: dict[str, list[list[list[int]]]] = {}

    for directory in mask_dirs_for_artifact(storage, artifact):
        if not directory.is_dir():
            continue

        for path in sorted(directory.glob(f"{stem}__*.png")):
            label = path.stem.split("__", 1)[-1]
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)

            if image is None:
                continue

            contours = contours_from_mask(image, max_side=max_side)

            if label in BUILDING_KINDS:
                contours = [_building_base_contour(
                    _bbox_of(c), 0.0, 0.0,
                ) for c in contours if _bbox_of(c)]

            if contours:
                masks.setdefault(label, []).extend(contours)

        if masks:
            break

    return masks


def contours_from_mask(
    mask: np.ndarray,
    max_side: int = MASK_MAX_SIDE,
) -> list[list[list[int]]]:
    """Бинарная маска → внешние контуры в пикселях исходного кадра."""

    array = np.asarray(mask, dtype=np.uint8)

    if array.ndim != 2 or array.size == 0:
        return []

    binary = (array > 127).astype(np.uint8)

    if not binary.any():
        return []

    # Контуры ищем в уменьшенном разрешении, затем возвращаем в
    # координаты кадра: иначе на 1280 px контур дороги — тысячи точек.
    height, width = binary.shape[:2]
    scale = min(1.0, float(max_side) / max(height, width))

    if scale < 1.0:
        small = cv2.resize(
            binary,
            (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
            interpolation=cv2.INTER_NEAREST,
        )
    else:
        small = binary

    found, _ = cv2.findContours(
        small,
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_SIMPLE,
    )

    min_area = max(8.0, small.size * 0.002)
    contours: list[list[list[int]]] = []

    for contour in found:
        if cv2.contourArea(contour) < min_area:
            continue

        approx = cv2.approxPolyDP(
            contour,
            max(1.0, 0.01 * cv2.arcLength(contour, True)),
            True,
        )

        points = approx.reshape(-1, 2).astype(float) / max(scale, 1e-9)

        contours.append([
            [int(round(x)), int(round(y))]
            for x, y in points
        ])

    return contours


def fallback_masks(frame: dict) -> dict[str, list[list[list[int]]]]:
    """Контуры из объектов, гео-улик и дорожных эпизодов."""

    size = frame.get("size") or []
    width = float(size[0]) if len(size) == 2 and size[0] else 0.0
    height = float(size[1]) if len(size) == 2 and size[1] else 0.0

    masks: dict[str, list[list[list[int]]]] = {}

    for item in frame.get("objects") or []:
        label = str(item.get("label") or "")
        bbox = item.get("bbox")

        if not bbox or len(bbox) != 4:
            continue

        kind = FALLBACK_AREA.get(label)
        if not kind:
            continue

        if kind in BUILDING_KINDS:
            contour = _building_base_contour(bbox, width, height)
        else:
            contour = _bbox_contour(bbox, width, height)

        if contour:
            masks.setdefault(kind, []).append(contour)

    for clue in frame.get("geo_clues") or []:
        polygon = clue.get("polygon")
        label = str(clue.get("type") or clue.get("label") or "")
        kind = {
            "water": "water",
            "river": "river",
            "bridge": "road",
            "building_ruin": "building",
            "settlement_trace": "building",
        }.get(label)

        if not kind or not polygon:
            continue

        contour = [
            [int(round(float(point[0]))), int(round(float(point[1])))]
            for point in polygon
            if isinstance(point, (list, tuple)) and len(point) >= 2
        ]

        if len(contour) >= 3:
            masks.setdefault(kind, []).append(contour)

    return masks


def road_contour_from_geometry(
    geometry: dict | None,
    width: float,
    height: float,
) -> list[list[int]]:
    """Коридор дороги из Hough-детектора → контур в пикселях.

    place_profile.road отдаёт нормализованные строки коридора
    (y, left_x, right_x). Для BEV этого достаточно: контур нужен
    только для получения центральной линии.

    Это запасной путь для случаев, когда семантическая модель не
    узнаёт дорогу: асфальт под острым углом SegFormer (ADE20K)
    относит к earth/rock.
    """

    if not isinstance(geometry, dict) or not width or not height:
        return []

    rows = ((geometry.get("image_geometry") or {}).get("rows")) or []

    if len(rows) < 2:
        return []

    left: list[list[int]] = []
    right: list[list[int]] = []

    for row in rows:
        try:
            y = float(row["y"]) * height
            lx = float(row["left_x"]) * width
            rx = float(row["right_x"]) * width
        except (KeyError, TypeError, ValueError):
            continue

        if rx <= lx:
            continue

        left.append([int(round(lx)), int(round(y))])
        right.append([int(round(rx)), int(round(y))])

    if len(left) < 2:
        return []

    return left + list(reversed(right))


def road_mask_from_frame(
    image: np.ndarray,
) -> list[list[int]]:
    """Hough-коридор дороги на кадре → контур в пикселях."""

    try:
        from app.services.placeProfileService.road import analyse_road
    except ImportError:
        return []

    try:
        geometry = analyse_road(image)
    except Exception:  # noqa: BLE001
        return []

    if not geometry:
        return []

    height, width = image.shape[:2]

    return road_contour_from_geometry(geometry, width, height)


def road_polyline_from_geometry(
    geometry: dict | None,
    width: float,
    height: float,
    samples: int = 9,
) -> list[list[int]]:
    """Дорога поперёк кадра → линия в пикселях.

    Когда асфальт пересекает кадр, центральная линия по строкам
    вырождается в точку: у всех строк середина одна. Но сама полоса
    видна как горизонтальная лента, и её ось — линия слева направо.
    Такая линия после проекции даёт поперечную дорогу в BEV.
    """

    if not isinstance(geometry, dict) or not width or not height:
        return []

    image_geometry = geometry.get("image_geometry") or {}
    band = image_geometry.get("band")

    if not isinstance(band, dict):
        return []

    try:
        top = float(band["top"]) * height
        bottom = float(band["bottom"]) * height
    except (KeyError, TypeError, ValueError):
        return []

    y = (top + bottom) / 2.0
    line: list[list[int]] = []

    for index in range(max(2, samples)):
        x = width * index / (max(2, samples) - 1)
        line.append([int(round(x)), int(round(y))])

    return line


def road_from_frame(
    image: np.ndarray,
) -> tuple[str, list[list[int]]]:
    """Дорога на кадре: ("contour"|"line"|"", точки)."""

    try:
        from app.services.placeProfileService.road import analyse_road
    except ImportError:
        return "", []

    try:
        geometry = analyse_road(image)
    except Exception:  # noqa: BLE001
        return "", []

    if not geometry:
        return "", []

    height, width = image.shape[:2]

    if geometry.get("method") == "horizontal":
        line = road_polyline_from_geometry(geometry, width, height)

        return ("line", line) if line else ("", [])

    contour = road_contour_from_geometry(geometry, width, height)

    return ("contour", contour) if contour else ("", [])


def _bbox_of(contour: list) -> list[float]:
    """Габарит контура [[u, v], ...] → [x1, y1, x2, y2]."""

    try:
        array = np.asarray(contour, dtype=float)
    except (TypeError, ValueError):
        return []

    if array.ndim != 2 or array.shape[1] < 2 or not len(array):
        return []

    return [
        float(array[:, 0].min()),
        float(array[:, 1].min()),
        float(array[:, 0].max()),
        float(array[:, 1].max()),
    ]


def _bbox_contour(
    bbox,
    width: float,
    height: float,
) -> list[list[int]]:
    """bbox в пикселях или долях → контур."""

    try:
        x1, y1, x2, y2 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return []

    if not all(math.isfinite(value) for value in (x1, y1, x2, y2)):
        return []

    # bbox из SegFormer нормирован (0..1), из детектора — пиксели.
    if max(x1, y1, x2, y2) <= 1.5 and width and height:
        x1, x2 = x1 * width, x2 * width
        y1, y2 = y1 * height, y2 * height

    if x2 <= x1 or y2 <= y1:
        return []

    return [
        [int(round(x1)), int(round(y1))],
        [int(round(x2)), int(round(y1))],
        [int(round(x2)), int(round(y2))],
        [int(round(x1)), int(round(y2))],
    ]


def _building_base_contour(
    bbox,
    width: float,
    height: float,
    share: float = 0.25,
) -> list[list[int]]:
    """bbox здания → полоса у основания фасада.

    Вертикальный bbox целиком в BEV непригоден: верх фасада
    проецируется за горизонт и отбрасывается, от полигона остаётся
    пара точек. Берём нижнюю часть бокса — она гарантированно
    лежит на земле и даёт footprint основания.
    """

    try:
        x1, y1, x2, y2 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return []

    if not all(math.isfinite(value) for value in (x1, y1, x2, y2)):
        return []

    if max(x1, y1, x2, y2) <= 1.5 and width and height:
        x1, x2 = x1 * width, x2 * width
        y1, y2 = y1 * height, y2 * height

    if x2 <= x1 or y2 <= y1:
        return []

    top = y2 - (y2 - y1) * max(0.05, min(1.0, share))

    return [
        [int(round(x1)), int(round(top))],
        [int(round(x2)), int(round(top))],
        [int(round(x2)), int(round(y2))],
        [int(round(x1)), int(round(y2))],
    ]


def _safe_label(label: str) -> str:
    value = "".join(
        char if char.isalnum() or char in "_-" else "_"
        for char in str(label).lower()
    )

    return value or "mask"


__all__ = [
    "MASK_LABELS",
    "MASKS_DIR",
    "MASK_MAX_SIDE",
    "contours_from_mask",
    "fallback_masks",
    "load_frame_masks",
    "mask_dir",
    "mask_dirs_for_artifact",
    "road_contour_from_geometry",
    "road_from_frame",
    "road_mask_from_frame",
    "road_polyline_from_geometry",
    "save_mask",
]
