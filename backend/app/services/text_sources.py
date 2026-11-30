"""Единый доступ к тексту, распознанному в visual_analysis.

Раньше текст жил в отдельной стадии ``ocr`` и её наблюдениях. Теперь
OCR — подэтап визуального анализа, поэтому всем потребителям нужен
один способ достать надписи, не зная деталей раскладки результата.

Функции:
- ``frame_observations`` — сырые наблюдения по кадрам (для поиска
  повторов и таймкодов);
- ``text_observations`` — агрегированные улики «один объект — одно
  наблюдение» (для досье, отчёта и поиска);
- ``frames`` — кадры визуального анализа с artifact и timestamp.
"""

from __future__ import annotations


STAGE = "visual_analysis"


def _stage(stages: dict) -> dict:
    return (stages or {}).get(STAGE) or {}


def available(stages: dict) -> bool:
    stage = _stage(stages)

    return stage.get("status") in ("completed", "partial")


def is_text(item) -> bool:
    """Относится ли наблюдение к распознанному тексту."""

    if not isinstance(item, dict):
        return False

    data = item.get("data") or {}

    if data.get("kind") == "text_observation":
        return True

    return item.get("extractor") == "rapidocr"


def frames(stages: dict) -> list[dict]:
    """Кадры visual_analysis, у которых есть artifact."""

    if not available(stages):
        return []

    result = _stage(stages).get("result") or {}
    collected = []

    for frame in result.get("frames") or []:
        if not isinstance(frame, dict):
            continue

        artifact = frame.get("artifact")

        if not artifact:
            continue

        collected.append(frame)

    return collected


def text_observations(stages: dict) -> list[dict]:
    """Агрегированные текстовые улики (по одной на объект)."""

    if not available(stages):
        return []

    stage = _stage(stages)
    result = stage.get("result") or {}
    items = result.get("text_observations")

    if isinstance(items, list) and items:
        return [
            item
            for item in items
            if isinstance(item, dict) and item.get("text")
        ]

    return [
        item
        for item in stage.get("observations") or []
        if is_text(item) and item.get("text")
    ]


def frame_observations(stages: dict) -> list[dict]:
    """Сырые текстовые наблюдения по кадрам."""

    collected = []

    for frame in frames(stages):
        for item in frame.get("text_observations") or []:
            if is_text(item) and item.get("text"):
                collected.append(item)

    if collected:
        return collected

    return text_observations(stages)


__all__ = [
    "available",
    "frame_observations",
    "frames",
    "is_text",
    "text_observations",
]
