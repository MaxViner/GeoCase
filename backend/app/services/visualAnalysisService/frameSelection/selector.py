"""Финальный отбор кадров под бюджет.

Правила простые и предсказуемые:
- из каждого кластера берём 1–3 лучших кадра по скору;
- добавляем страховочную равномерную выборку, чтобы не потерять
  улику, которую скрининг недооценил;
- жёстко укладываемся в бюджет, сохраняя хотя бы по одному кадру
  на кластер.
"""

from __future__ import annotations

from app.config import (
    FRAME_SELECTION_MIN_SCORE,
    FRAME_SELECTION_PER_CLUSTER,
    FRAME_SELECTION_RESCUE_INTERVAL,
    MAX_ANALYSIS_FRAMES,
)


def _clamp_budget(budget: int) -> int:
    return max(1, min(MAX_ANALYSIS_FRAMES, int(budget)))


def _trim(
    selected: list[int],
    scores: list[float],
    clusters: list[int],
    budget: int,
) -> list[int]:
    """Урезать выбор до бюджета: сначала по одному на кластер, затем скор."""

    if len(selected) <= budget:
        return selected

    keep: list[int] = []
    seen: set[int] = set()

    for index in sorted(selected, key=lambda item: -scores[item]):
        cluster = clusters[index]

        if cluster in seen:
            continue

        keep.append(index)
        seen.add(cluster)

        if len(keep) >= budget:
            return keep

    for index in sorted(selected, key=lambda item: -scores[item]):
        if len(keep) >= budget:
            break

        if index not in keep:
            keep.append(index)

    return keep


def select_indices(
    samples: list[dict],
    scores: list[float],
    clusters: list[int],
    duration: float,
    budget: int,
    *,
    per_cluster: int = FRAME_SELECTION_PER_CLUSTER,
    rescue_interval: float = FRAME_SELECTION_RESCUE_INTERVAL,
    min_score: float = FRAME_SELECTION_MIN_SCORE,
) -> list[int]:
    """Вернуть индексы отобранных кадров в порядке времени."""

    if not samples:
        return []

    budget = _clamp_budget(budget)
    per_cluster = max(1, min(3, int(per_cluster)))
    by_cluster: dict[int, list[int]] = {}

    for index, cluster in enumerate(clusters):
        by_cluster.setdefault(cluster, []).append(index)

    selected: list[int] = []

    for cluster, indices in by_cluster.items():
        ranked = sorted(indices, key=lambda item: -scores[item])

        for index in ranked[:per_cluster]:
            if index not in selected:
                selected.append(index)

    # Страховка: один кадр на каждый интервал, даже если скор низкий.
    if duration > 0 and rescue_interval > 0:
        timestamp = rescue_interval / 2.0

        while timestamp < duration:
            nearest = min(
                range(len(samples)),
                key=lambda item: abs(
                    float(samples[item].get("timestamp", 0.0)) - timestamp
                ),
            )

            if nearest not in selected:
                selected.append(nearest)

            timestamp += rescue_interval

    # Явно слабые кадры из кластеров не берём, если есть альтернатива,
    # но страховочную выборку оставляем.
    strong = [
        index
        for index in selected
        if scores[index] >= min_score
    ]

    if strong:
        selected = strong

    if not selected:
        selected = [max(range(len(samples)), key=lambda item: scores[item])]

    selected = _trim(selected, scores, clusters, budget)
    selected.sort(key=lambda item: float(samples[item].get("timestamp", 0.0)))

    return selected
