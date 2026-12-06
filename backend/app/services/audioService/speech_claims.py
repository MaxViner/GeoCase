"""Речевые утверждения как улики (ТЗ 4.mp4, B2/E12).

Речь — полноценный канал: «большая усадьба», «второй этаж»,
«церковь», «балкон», «жара 25» не должны оставаться только в
конспекте. Модуль извлекает claim'ы с типом, цитатой, таймкодом и
уверенностью, чтобы связать их с кадрами и отдать в досье.

Это не понимание смысла, а словарь маркеров: каждое утверждение
помечается ``source="speech"`` и цитатой, чтобы отчёт не выдавал
речь за измеренный факт.
"""

from __future__ import annotations

import re

CLAIMS: tuple[tuple[str, str, re.Pattern], ...] = (
    (
        "manor",
        "Усадьба",
        re.compile(r"усадьб|усадит"),
    ),
    (
        "church",
        "Церковь",
        re.compile(r"церков"),
    ),
    (
        "floors",
        "Второй этаж",
        re.compile(r"втор(ой|ого)\s+этаж|два\s+этаж|2\s*этаж"),
    ),
    (
        "column",
        "Колонна",
        re.compile(r"колонн"),
    ),
    (
        "balcony",
        "Балкон",
        re.compile(r"балкон"),
    ),
    (
        "foundation",
        "Фундамент",
        re.compile(r"фундамент"),
    ),
    (
        "path",
        "Тропинка",
        re.compile(r"тропин|тропк|дорожк"),
    ),
    (
        "distance_200",
        "Около 200 метров",
        re.compile(r"200\s*метр|двести\s*метр"),
    ),
    (
        "direction_left",
        "Слева",
        re.compile(r"слева|левее|налево"),
    ),
    (
        "summer_25",
        "Лето, около 25 °C",
        re.compile(r"жара|жару|25\s*градус|двадцать\s+пять"),
    ),
    (
        "river",
        "Река",
        re.compile(r"речк|река|реку|реки|рекой|ручей|ручья"),
    ),
)

LABELS_RU = {kind: label for kind, label, _ in CLAIMS}

_RIVER = re.compile(r"речк|река|реку|реки|рекой|ручей|ручья")

# Ширина реки в речи: «30–40 метров», «шириной 30 м», «метров
# тридцать». Это версия говорящего; модуль лишь переносит её в
# details.width_m, чтобы карта искала реку нужного класса.
_WIDTH_DIGITS = re.compile(
    r"(\d{1,4})\s*(?:[-–—]|до)\s*(\d{1,4})\s*(?:метр\w*|м)\b"
    r"|(\d{1,4})\s*(?:метр\w*|м)\b"
)

_NUM_WORD = (
    r"(десять|пятнадцать|двадцать(?:\s+пять)?|тридцать|сорок|"
    r"пятьдесят|шестьдесят|семьдесят|восемьдесят|девяносто|сто)"
)
_WIDTH_WORDS = re.compile(
    _NUM_WORD
    + r"\s*(?:[-–—]|до)?\s*"
    + _NUM_WORD
    + r"\s*(?:метр\w*|м)\b"
    + r"|"
    + _NUM_WORD
    + r"\s*(?:метр\w*|м)\b"
)

_NUM_VALUES = {
    "десять": 10.0,
    "пятнадцать": 15.0,
    "двадцать": 20.0,
    "двадцать пять": 25.0,
    "тридцать": 30.0,
    "сорок": 40.0,
    "пятьдесят": 50.0,
    "шестьдесят": 60.0,
    "семьдесят": 70.0,
    "восемьдесят": 80.0,
    "девяносто": 90.0,
    "сто": 100.0,
}


def _num(value: str) -> float | None:
    return _NUM_VALUES.get(" ".join(value.split()))


def width_m(text: str) -> tuple[float, float] | None:
    """Вытащить ширину в метрах из фразы (диапазон или число)."""

    normalized = text.lower().replace("ё", "е")

    match = _WIDTH_DIGITS.search(normalized)

    if match:
        if match.group(1) and match.group(2):
            low = float(match.group(1))
            high = float(match.group(2))
        else:
            low = high = float(match.group(3))

        return (min(low, high), max(low, high))

    match = _WIDTH_WORDS.search(normalized)

    if match:
        if match.group(1) and match.group(2):
            low = _num(match.group(1))
            high = _num(match.group(2))
        else:
            low = high = _num(match.group(3))

        if low and high:
            return (min(low, high), max(low, high))

    return None


def _segments(stages: dict) -> list[dict]:
    speech = (stages or {}).get("speech") or {}
    result = speech.get("result") or {}

    return [
        segment
        for segment in result.get("segments") or []
        if isinstance(segment, dict) and segment.get("text")
    ]


def extract_claims(stages: dict) -> list[dict]:
    """Извлечь речевые claim'ы из сегментов ASR."""

    claims: list[dict] = []

    for segment in _segments(stages):
        text = str(segment.get("text") or "").strip()

        if not text:
            continue

        normalized = text.lower().replace("ё", "е")
        start = float(segment.get("start") or 0.0)
        end = float(segment.get("end") or start)
        confidence = round(float(segment.get("probability") or 0.0), 3)

        for kind, label_ru, pattern in CLAIMS:
            if not pattern.search(normalized):
                continue

            claims.append({
                "kind": kind,
                "label_ru": label_ru,
                "quote": text,
                "start": round(start, 3),
                "end": round(end, 3),
                "confidence": confidence,
                "source": "speech",
            })

        # Ширина реки: отдельный claim с диапазоном в details.
        if _RIVER.search(normalized):
            width = width_m(normalized)

            if width:
                claims.append({
                    "kind": "river_width",
                    "label_ru": "Ширина реки",
                    "quote": text,
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "confidence": confidence,
                    "source": "speech",
                    "details": {
                        "width_m": [width[0], width[1]],
                        "width_source": "speech",
                    },
                })

    claims.sort(key=lambda item: (item["start"], item["kind"]))

    return claims


def by_kind(claims: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}

    for claim in claims:
        result.setdefault(claim["kind"], []).append(claim)

    return result


def first(claims: list[dict], kind: str) -> dict | None:
    for claim in claims:
        if claim["kind"] == kind:
            return claim

    return None


def summary_text(claims: list[dict]) -> str:
    """Короткая строка для наблюдения стадии."""

    if not claims:
        return "Речевых утверждений об объектах не найдено."

    seen: list[str] = []

    for claim in claims:
        if claim["label_ru"] not in seen:
            seen.append(claim["label_ru"])

    return (
        "Речь как улика: "
        + ", ".join(seen[:8])
        + ". Цитаты и таймкоды сохранены; это версия говорящего, "
        "а не измеренный факт."
    )


__all__ = [
    "CLAIMS",
    "by_kind",
    "extract_claims",
    "first",
    "summary_text",
    "width_m",
]
