"""Фильтр галлюцинаций и мусора распознавания речи.

Whisper возвращает сегменты даже на шуме и тишине. Фильтр отбрасывает
сегменты с низкой достоверностью, «пустые» длинные пассажи,
повторяющиеся фразы и типовые субтитровые заглушки. Оставшиеся, но
сомнительные сегменты помечаются ``uncertain`` — их улики получают
пониженный вес, а не молча исчезают.
"""

from __future__ import annotations

import re
from collections import Counter, deque

from app.config import (
    ASR_HALLUCINATION_PHRASES,
    ASR_MAX_NO_SPEECH_PROB,
    ASR_MAX_SEGMENT_SECONDS,
    ASR_MIN_AVG_LOGPROB,
    ASR_MIN_WORDS_LONG_SEGMENT,
    ASR_REPEAT_LIMIT,
    ASR_REPEAT_WINDOW,
    ASR_SOFT_AVG_LOGPROB,
)


_WORDS = re.compile(r"[\w]+", re.UNICODE)
_NORMALIZE = re.compile(r"[^\w\s]+", re.UNICODE)
_HALLUCINATIONS = {
    " ".join(value.casefold().split())
    for value in ASR_HALLUCINATION_PHRASES
}


def _text(value) -> str:
    return " ".join(str(value or "").split())


def _key(value) -> str:
    return " ".join(
        _NORMALIZE.sub(" ", str(value or "")).casefold().split()
    )


def _words(value) -> int:
    return len(_WORDS.findall(str(value or "")))


def _number(value, default: float = 0.0) -> float:
    try:
        return float(value)

    except (TypeError, ValueError):
        return default


def filter_segments(segments: list[dict]) -> tuple[list[dict], dict]:
    """Вернуть очищенные сегменты и отчёт фильтра."""

    kept: list[dict] = []
    rejected: list[dict] = []
    reasons: Counter = Counter()
    recent: deque[str] = deque(maxlen=max(1, ASR_REPEAT_WINDOW))

    for segment in segments or []:
        if not isinstance(segment, dict):
            continue

        text = _text(segment.get("text"))
        key = _key(text)
        duration = max(
            0.0,
            _number(segment.get("end"))
            - _number(segment.get("start")),
        )
        avg_logprob = _number(segment.get("avg_logprob"))
        no_speech = _number(segment.get("no_speech_prob"))

        reason = None

        if not text or not _words(text):
            reason = "пустой текст"

        elif key in _HALLUCINATIONS:
            reason = "типовая субтитровая заглушка"

        elif avg_logprob < ASR_MIN_AVG_LOGPROB:
            reason = "низкая достоверность распознавания"

        elif no_speech > ASR_MAX_NO_SPEECH_PROB:
            reason = "высокая вероятность отсутствия речи"

        elif (
            duration > ASR_MAX_SEGMENT_SECONDS
            and _words(text) < ASR_MIN_WORDS_LONG_SEGMENT
        ):
            reason = "длинный пустой пассаж"

        elif recent.count(key) >= ASR_REPEAT_LIMIT:
            reason = "повторяющаяся фраза"

        if reason:
            reasons[reason] += 1
            rejected.append({
                "start": segment.get("start"),
                "end": segment.get("end"),
                "text": text[:200],
                "reason": reason,
            })
            continue

        cleaned = dict(segment)
        cleaned["text"] = text
        cleaned["uncertain"] = bool(
            segment.get("uncertain")
            or avg_logprob < ASR_SOFT_AVG_LOGPROB
            or no_speech > ASR_MAX_NO_SPEECH_PROB / 2
        )
        kept.append(cleaned)
        recent.append(key)

    report = {
        "total": len(segments or []),
        "kept": len(kept),
        "rejected": len(rejected),
        "reasons": dict(reasons),
        "examples": rejected[:10],
        "note": (
            f"Отфильтровано сегментов речи: {len(rejected)}."
            if rejected
            else ""
        ),
    }

    return kept, report


__all__ = ["filter_segments"]
