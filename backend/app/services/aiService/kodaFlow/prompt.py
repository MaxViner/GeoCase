"""Промпт и схема ответа для блока «Агент» в потоке Koda Desktop.

Поток получает кадры + текстовое описание и обязан вернуть JSON по
схеме ANSWER_SCHEMA. Поля схемы намеренно повторяют имена полей
ввода стадии map_localization (app/services/mapLocalizationService/
inputs.py), чтобы ответ превращался в overrides почти без потерь.
"""

from __future__ import annotations

import json

from app.config import PLACE_PRECISION_RADIUS_KM


MAX_DESCRIPTION_CHARS = 6000
MAX_EVIDENCE_CHARS = 12000


# Точность топонима → радиус неопределённости (км). Совпадает с
# PLACE_PRECISION_RADIUS_KM из config.py: блок «Агент» должен
# выбирать значение из этого списка, а не выдумывать своё.
PRECISION_CHOICES = sorted(PLACE_PRECISION_RADIUS_KM)

# Ландшафтные теги — те же ключи, что LANDSCAPE_KEYS в inputs.py.
LANDSCAPE_CHOICES = [
    "water",
    "forest",
    "field",
    "urban",
    "road",
    "wetland",
]


SYSTEM = """Ты — аналитик-геолокатор. Тебе дают кадры из видео и
текстовое описание съёмки. Определи, где снято видео, и верни
только JSON без пояснений и без markdown.

Правила:
- координаты выдумывать нельзя; если точного места нет, давай
  правдоподобные кандидаты-регионы и честно снижай confidence;
- каждая гипотеза обязана опираться на конкретный видимый признак,
  который перечислен в evidence;
- evidence — данные анализа, им доверяй больше, чем своим догадкам;
- расхождения между кадрами и текстом отражай в conflicts;
- confidence: 0.9+ прямая улика (адрес, GPS, номер дома), 0.6–0.9
  сильный косвенный признак, 0.3–0.6 гипотеза, ниже 0.3 — только
  если других версий нет;
- radius_km подбирай по масштабу объекта: город — десятки км,
  деревня — единицы, улица или объект — сотни метров;
- все тексты — на русском;
- верни ровно одну JSON-структуру, соответствующую схеме.

ГЛАВНОЕ ПРАВИЛО РЕГИОНА. Если в evidence задан "search_region" или
"known_area" (область, которую уже вычислил анализ видео) — ВСЕ
гипотезы, place_queries, region_query и координаты обязаны
относиться ТОЛЬКО к этому региону. Не предлагай объекты в других
областях, даже если архитектурно они похожи: регион пришёл из
улик видео, а не из твоей догадки. Если подходящих объектов не
знаешь — ставь lat/lon null и честно снижай confidence, но регион
не подменяй.
"""


SCHEMA = {
    "type": "object",
    "required": ["hypotheses"],
    "properties": {
        "hypotheses": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": {
                "type": "object",
                "required": ["label", "confidence"],
                "properties": {
                    "label": {"type": "string"},
                    "lat": {"type": ["number", "null"]},
                    "lon": {"type": ["number", "null"]},
                    "radius_km": {"type": ["number", "null"]},
                    "precision": {
                        "type": "string",
                        "enum": PRECISION_CHOICES + ["", "unknown"],
                    },
                    "confidence": {"type": "number"},
                    "group": {
                        "type": "string",
                        "enum": [
                            "geo",
                            "infra",
                            "toponym",
                            "admin",
                            "season",
                            "flora",
                            "fauna",
                            "landscape",
                            "text",
                        ],
                    },
                    "reason": {"type": "string"},
                    "next_check": {"type": "string"},
                },
            },
        },
        "place_queries": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": ["place_mention", "address", "place_name"],
                    },
                },
            },
        },
        "region_query": {"type": ["string", "null"]},
        "country": {"type": ["string", "null"]},
        "road_posts": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "road_ref": {"type": ["string", "null"]},
                    "km": {"type": ["number", "null"]},
                },
            },
        },
        "latitude_band": {
            "type": ["array", "null"],
            "minItems": 2,
            "maxItems": 2,
            "items": {"type": "number"},
        },
        "date_window": {
            "type": ["array", "null"],
            "minItems": 2,
            "maxItems": 2,
            "items": {"type": "string"},
        },
        "landscape": {
            "type": "array",
            "maxItems": 6,
            "items": {"type": "string", "enum": LANDSCAPE_CHOICES},
        },
        "exclude_areas": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "array",
                "minItems": 4,
                "maxItems": 4,
                "items": {"type": "number"},
            },
        },
        "summary": {"type": "string"},
        "search_queries": {
            "type": "array",
            "maxItems": 10,
            "items": {"type": "string"},
        },
        "conflicts": {
            "type": "array",
            "maxItems": 6,
            "items": {"type": "string"},
        },
        "confidence_note": {"type": "string"},
    },
}


def build_prompt(
    payload: dict,
    *,
    include_frames: bool = True,
) -> str:
    """Собрать текстовую часть промпта для блока «Агент».

    Кадры в поток передаются вложениями или ссылкой; здесь только
    текст: описание, улики, список кадров и схема ответа.
    """

    description = _clip(
        str(payload.get("description") or ""),
        MAX_DESCRIPTION_CHARS,
    )

    evidence = payload.get("evidence") or {}
    evidence_text = _clip(
        json.dumps(evidence, ensure_ascii=False, indent=1),
        MAX_EVIDENCE_CHARS,
    )

    frames = payload.get("frames") or []

    frame_lines = [
        f"  кадр {item.get('index')}: "
        f"{_timestamp_text(item.get('timestamp'))}"
        for item in frames
    ]

    parts = [
        "ЗАДАЧА: определи место съёмки по кадрам и описанию.",
        "",
        "ОПИСАНИЕ СЪЁМКИ:",
        description or "(описание не передано)",
        "",
        "УЛИКИ АНАЛИЗА (JSON):",
        evidence_text or "(улики отсутствуют)",
    ]

    if include_frames and frame_lines:
        parts += [
            "",
            f"КАДРЫ ({len(frames)} шт., переданы вложениями):",
            *frame_lines,
        ]

    parts += [
        "",
        "ФОРМАТ ОТВЕТА — только JSON по схеме:",
        json.dumps(SCHEMA, ensure_ascii=False),
        "",
        "Ответь одним JSON-объектом без каких-либо пояснений.",
    ]

    return "\n".join(parts)


def schema_text() -> str:
    """Схема для поля «Схема ответа» блока Агент."""

    return json.dumps(SCHEMA, ensure_ascii=False, indent=2)


def _clip(text: str, limit: int) -> str:
    text = text.strip()

    return text[:limit] if len(text) > limit else text


def _timestamp_text(value) -> str:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return "время неизвестно"

    return f"{int(seconds // 60):02d}:{seconds % 60:04.1f}"


__all__ = [
    "LANDSCAPE_CHOICES",
    "MAX_EVIDENCE_CHARS",
    "PRECISION_CHOICES",
    "SCHEMA",
    "SYSTEM",
    "build_prompt",
    "schema_text",
]
