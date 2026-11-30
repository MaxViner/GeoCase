"""Кластеризация улик по фрагментам ролика.

Локализованные улики (птица в конкретном фрагменте, км-столб)
получают cluster_id c1/c2/…, а улики «на всё видео» (фенология,
профиль) — global. Движок гипотез не смешивает чужие кластеры.
"""

from __future__ import annotations


CLUSTER_WINDOW = 12.0
GLOBAL_CLUSTER = "global"


def _number(value) -> float:
    try:
        return float(value)

    except (TypeError, ValueError):
        return 0.0


def is_global(start: float, end: float, duration: float) -> bool:
    """Улика описывает всё видео, а не отдельный фрагмент."""

    if start <= 0.5 and end <= 0.5:
        return True

    if duration > 0 and start <= 0.5 and end >= duration * 0.8:
        return True

    return False


def assign_clusters(
    evidence: list[dict],
    duration: float = 0.0,
    window: float = CLUSTER_WINDOW,
) -> list[str]:
    """Вернуть cluster_id для каждой улики в исходном порядке."""

    ids = [GLOBAL_CLUSTER] * len(evidence)
    localized = []

    for index, item in enumerate(evidence):
        start = _number(item.get("start"))
        end = _number(item.get("end"))

        if is_global(start, end, duration):
            continue

        localized.append((start, end, index))

    localized.sort(key=lambda entry: entry[0])

    cluster = 0
    last_end = None

    for start, end, index in localized:
        if last_end is None or start - last_end > window:
            cluster += 1
            last_end = end
        else:
            last_end = max(last_end, end)

        ids[index] = f"c{cluster}"

    return ids


__all__ = [
    "CLUSTER_WINDOW",
    "GLOBAL_CLUSTER",
    "assign_clusters",
    "is_global",
]
