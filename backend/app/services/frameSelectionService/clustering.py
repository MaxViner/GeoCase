"""Кластеризация кадров скрининга по сценам.

Если стадия scenes уже нашла интервалы, используем их как готовые
границы. Иначе сцены выделяются по гистограммам яркости: заметное
изменение распределения — новая сцена. Это дешёвая замена CLIP на
малом разрешении, без отдельной модели.
"""

from __future__ import annotations

import numpy as np

HISTOGRAM_BINS = 32
HISTOGRAM_DISTANCE = 0.35


def _histogram(gray: np.ndarray) -> np.ndarray:
    histogram = np.histogram(
        gray,
        bins=HISTOGRAM_BINS,
        range=(0, 256),
    )[0].astype(float)
    total = histogram.sum() or 1.0

    return histogram / total


def _distance(left: np.ndarray, right: np.ndarray) -> float:
    return 0.5 * float(np.abs(left - right).sum())


def scene_intervals(stages: dict) -> list[tuple[float, float]]:
    stage = (stages or {}).get("scenes") or {}

    if stage.get("status") != "completed":
        return []

    intervals = []

    for value in (stage.get("result") or {}).get("intervals") or []:
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            continue

        try:
            start, end = float(value[0]), float(value[1])
        except (TypeError, ValueError):
            continue

        intervals.append((min(start, end), max(start, end)))

    return intervals


def cluster_samples(
    samples: list[dict],
    stages: dict | None = None,
    *,
    distance: float = HISTOGRAM_DISTANCE,
) -> list[int]:
    """Вернуть номер кластера для каждого кадра скрининга."""

    if not samples:
        return []

    intervals = scene_intervals(stages or {})

    if intervals:
        clusters = []
        outside = max(len(intervals), 1)

        for sample in samples:
            timestamp = float(sample.get("timestamp", 0.0))
            index = next(
                (
                    position
                    for position, (start, end) in enumerate(intervals)
                    if start <= timestamp <= end
                ),
                None,
            )
            clusters.append(index if index is not None else outside)

        return clusters

    clusters = [0]
    reference = _histogram(samples[0]["gray"])
    current = 0

    for sample in samples[1:]:
        histogram = _histogram(sample["gray"])

        if _distance(histogram, reference) > distance:
            current += 1
            reference = histogram

        clusters.append(current)

    return clusters


def boundaries(clusters: list[int]) -> set[int]:
    """Индексы кадров, с которых начинается новая сцена."""

    return {
        index
        for index in range(1, len(clusters))
        if clusters[index] != clusters[index - 1]
    }
