"""Сигналы информативности кадра и их взвешенная сумма.

Сигналы намеренно дешёвые и объяснимые: движение между соседними
кадрами скрининга, резкость, энтропия яркости, плотность краёв и
бонус за границу сцены. Веса — в конфиге, их калибруют на эталонных
видео.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from app.config import FRAME_SELECTION_WEIGHTS


def _clip(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def frame_signals(
    gray: np.ndarray,
    previous: np.ndarray | None = None,
    *,
    scene_boundary: bool = False,
) -> dict:
    """Посчитать сырые сигналы одного кадра."""

    motion = 0.0

    if previous is not None and getattr(previous, "shape", None) == gray.shape:
        motion = _clip(float(np.abs(
            gray.astype(np.int16) - previous.astype(np.int16)
        ).mean()) / 64.0)

    laplacian = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    sharpness = _clip(math.log1p(laplacian) / math.log1p(2000.0))

    histogram = np.histogram(gray, bins=32, range=(0, 256))[0]
    total = float(histogram.sum()) or 1.0
    probabilities = histogram / total
    probabilities = probabilities[probabilities > 0]
    entropy = _clip(
        float(-(probabilities * np.log2(probabilities)).sum()) / 5.0
    )

    edges = _clip(
        float((cv2.Canny(gray, 80, 160) > 0).mean()) * 4.0
    )

    return {
        "motion": round(motion, 3),
        "sharpness": round(sharpness, 3),
        "entropy": round(entropy, 3),
        "edges": round(edges, 3),
        "scene": 1.0 if scene_boundary else 0.0,
    }


def combine(signals: dict, weights: dict | None = None) -> float:
    weights = weights or FRAME_SELECTION_WEIGHTS
    total = sum(max(0.0, float(value)) for value in weights.values()) or 1.0

    score = sum(
        float(signals.get(name, 0.0)) * max(0.0, float(weight))
        for name, weight in weights.items()
    )

    return round(_clip(score / total), 3)


def score_samples(
    samples: list[dict],
    scene_boundaries: set[int] | None = None,
) -> tuple[list[float], list[dict]]:
    """Посчитать сигналы и скор для каждого кадра скрининга."""

    boundaries = scene_boundaries or set()
    scores: list[float] = []
    details: list[dict] = []
    previous = None

    for index, sample in enumerate(samples):
        signals = frame_signals(
            sample["gray"],
            previous,
            scene_boundary=index in boundaries,
        )
        details.append(signals)
        scores.append(combine(signals))
        previous = sample["gray"]

    return scores, details
