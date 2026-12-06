"""Модель BEV-скетча местности.

Скетч — это то, что видно с земли, перенесённое на плоскость:
полилинии дорог и рек, полигоны леса и полей, точки-якоря.
Координаты — локальные метры: X — восток, Y — север.

Модуль не знает ни о видео, ни о карте: он только хранит
геометрию и умеет её дискретизировать. Проекция кадра в скетч
живёт в projection.py, сопоставление с OSM — в matcher.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

Point = tuple[float, float]

# Порог, ниже которого скетч не даёт статистически значимого
# совпадения формы: короткий фрагмент ложится почти на любую дорогу.
MIN_SKETCH_LENGTH_M = 200.0
MIN_BBOX_DIAGONAL_M = 120.0
MIN_TURN_DEG = 25.0
STRONG_SKETCH_LENGTH_M = 400.0


@dataclass
class PointMark:
    """Точка-якорь: знак, развилка, мост, отдельное строение."""

    x: float
    y: float
    kind: str = "anchor"
    label: str | None = None
    confidence: float = 1.0


@dataclass
class Polyline:
    """Линейный объект: дорога, река, тропа."""

    points: list[Point] = field(default_factory=list)
    kind: str = "road"

    def length_m(self) -> float:
        return _path_length(self.points)

    def resample(self, step_m: float = 5.0) -> list[Point]:
        """Точки через равные интервалы вдоль линии."""

        if step_m <= 0 or len(self.points) < 2:
            return list(self.points)

        result = [self.points[0]]
        carry = 0.0

        for first, second in zip(self.points, self.points[1:]):
            segment = _distance(first, second)

            if segment <= 1e-9:
                continue

            offset = step_m - carry

            while offset <= segment:
                ratio = offset / segment
                result.append((
                    first[0] + (second[0] - first[0]) * ratio,
                    first[1] + (second[1] - first[1]) * ratio,
                ))
                offset += step_m

            carry = segment - (offset - step_m)

        if _distance(result[-1], self.points[-1]) > 1e-6:
            result.append(self.points[-1])

        return result


@dataclass
class LandPoly:
    """Площадной объект: лес, поле, вода."""

    points: list[Point] = field(default_factory=list)
    kind: str = "forest"


@dataclass
class Sketch:
    """Набор геометрии, собранный по одному видео или его участку."""

    polylines: list[Polyline] = field(default_factory=list)
    polygons: list[LandPoly] = field(default_factory=list)
    points: list[PointMark] = field(default_factory=list)
    video_id: str = ""

    def bbox(self) -> tuple[float, float, float, float] | None:
        """Габарит скетча в локальных метрах."""

        xs: list[float] = []
        ys: list[float] = []

        for line in self.polylines:
            xs.extend(point[0] for point in line.points)
            ys.extend(point[1] for point in line.points)

        for polygon in self.polygons:
            xs.extend(point[0] for point in polygon.points)
            ys.extend(point[1] for point in polygon.points)

        xs.extend(point.x for point in self.points)
        ys.extend(point.y for point in self.points)

        if not xs:
            return None

        return min(xs), min(ys), max(xs), max(ys)

    def length_m(self) -> float:
        """Суммарная длина линейных объектов."""

        return sum(line.length_m() for line in self.polylines)

    def polylines_of(self, kind: str | None = None) -> list[Polyline]:
        if kind is None:
            return list(self.polylines)

        return [line for line in self.polylines if line.kind == kind]

    def discretize(
        self,
        kind: str | None = None,
        step_m: float = 5.0,
    ) -> list[Point]:
        """Точки для матчинга: линии с шагом плюс якоря."""

        result: list[Point] = []

        for line in self.polylines_of(kind):
            result.extend(line.resample(step_m))

        if kind is None:
            result.extend((point.x, point.y) for point in self.points)

        return result

    def quality(self) -> dict:
        """Пригодность скетча для геометрического матчинга.

        Короткий или вырожденный скетч (одна прямая, набор
        параллельных обрывков) ложится почти на любую дорожную сеть
        с покрытием 1.0. Такой результат нельзя выдавать за
        уверенное совпадение, поэтому качество оценивается отдельно
        от покрытия.
        """

        bbox = self.bbox()
        length = self.length_m()

        if bbox is None:
            return {
                "sufficient": False,
                "length_m": 0.0,
                "diagonal_m": 0.0,
                "reason": "скетч пуст",
            }

        diagonal = math.hypot(bbox[2] - bbox[0], bbox[3] - bbox[1])
        road = self.discretize("road", step_m=20.0)
        turn = _max_turn_deg(road)

        if length < MIN_SKETCH_LENGTH_M:
            reason = (
                f"скетч короче {MIN_SKETCH_LENGTH_M:.0f} м: "
                "совпадение формы статистически незначимо"
            )
        elif diagonal < MIN_BBOX_DIAGONAL_M:
            reason = (
                f"скетч занимает меньше {MIN_BBOX_DIAGONAL_M:.0f} м "
                "по габариту: форма неразличима"
            )
        elif turn < MIN_TURN_DEG and length < STRONG_SKETCH_LENGTH_M:
            reason = (
                "скетч почти прямой и короткий: возможен сдвиг вдоль "
                "кривой, нужны якоря или участок длиннее "
                f"{STRONG_SKETCH_LENGTH_M:.0f} м"
            )
        else:
            reason = None

        return {
            "sufficient": reason is None,
            "length_m": round(length, 1),
            "diagonal_m": round(diagonal, 1),
            "max_turn_deg": round(turn, 1),
            "reason": reason,
        }

    def split(self, max_leg_m: float = 300.0) -> list[Sketch]:

        if max_leg_m <= 0:
            return [self]

        chunks: list[Sketch] = []

        for line in self.polylines:
            for part in _split_polyline(line, max_leg_m):
                chunks.append(Sketch(
                    polylines=[part],
                    video_id=self.video_id,
                ))

        if not chunks:
            chunks.append(Sketch(
                polygons=list(self.polygons),
                points=list(self.points),
                video_id=self.video_id,
            ))

        else:
            chunks[0].polygons.extend(self.polygons)

            for point in self.points:
                nearest = min(
                    chunks,
                    key=lambda chunk: _distance_to_sketch(point, chunk),
                )
                nearest.points.append(point)

        return chunks


def _split_polyline(line: Polyline, max_leg_m: float) -> list[Polyline]:
    """Разрезать линию на куски не длиннее max_leg_m."""

    if line.length_m() <= max_leg_m:
        return [Polyline(points=list(line.points), kind=line.kind)]

    chunks: list[Polyline] = []
    current: list[Point] = [line.points[0]]
    current_length = 0.0

    for first, second in zip(line.points, line.points[1:]):
        segment = _distance(first, second)

        if segment <= 1e-9:
            continue

        remaining = segment
        cursor = first

        while current_length + remaining > max_leg_m:
            needed = max_leg_m - current_length
            ratio = needed / remaining
            cut = (
                cursor[0] + (second[0] - cursor[0]) * ratio,
                cursor[1] + (second[1] - cursor[1]) * ratio,
            )
            current.append(cut)
            chunks.append(Polyline(points=current, kind=line.kind))

            current = [cut]
            current_length = 0.0
            remaining -= needed
            cursor = cut

        current.append(second)
        current_length += remaining

    if len(current) >= 2:
        chunks.append(Polyline(points=current, kind=line.kind))

    return chunks


def _max_turn_deg(points: list[Point]) -> float:
    """Максимальный поворот между соседними сегментами, градусы."""

    if len(points) < 3:
        return 0.0

    best = 0.0

    for first, second, third in zip(points, points[1:], points[2:]):
        a1 = math.atan2(second[1] - first[1], second[0] - first[0])
        a2 = math.atan2(third[1] - second[1], third[0] - second[0])
        delta = abs(math.degrees(a2 - a1)) % 360.0

        if delta > 180.0:
            delta = 360.0 - delta

        best = max(best, delta)

    return best


def _distance(first: Point, second: Point) -> float:
    return math.hypot(second[0] - first[0], second[1] - first[1])


def _path_length(points: list[Point]) -> float:
    return sum(
        _distance(first, second)
        for first, second in zip(points, points[1:])
    )


def _distance_to_sketch(point: Point, sketch: Sketch) -> float:
    """Расстояние от точки до ближайшего линейного объекта."""

    best = math.inf

    for line in sketch.polylines:
        for first, second in zip(line.points, line.points[1:]):
            best = min(best, _point_to_segment(point, first, second))

    return best


def _point_to_segment(point: Point, first: Point, second: Point) -> float:
    dx = second[0] - first[0]
    dy = second[1] - first[1]
    denominator = dx * dx + dy * dy

    if denominator <= 1e-12:
        return _distance(point, first)

    ratio = max(0.0, min(1.0, (
        (point[0] - first[0]) * dx
        + (point[1] - first[1]) * dy
    ) / denominator))

    projection = (
        first[0] + dx * ratio,
        first[1] + dy * ratio,
    )

    return _distance(point, projection)


__all__ = [
    "LandPoly",
    "MIN_BBOX_DIAGONAL_M",
    "MIN_SKETCH_LENGTH_M",
    "MIN_TURN_DEG",
    "PointMark",
    "Polyline",
    "Sketch",
]
