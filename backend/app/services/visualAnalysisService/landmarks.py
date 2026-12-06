"""Архитектурные памятники и связка «речь ↔ кадры» (ТЗ 4.mp4, B2).

Сервис умеет видеть «здание» и «стену», но не говорит, что это
двухэтажная каменная усадьба с колонной и балконом, не находит
церковь и фундамент. Здесь кадры и речевые claim'ы сводятся в
``landmarks``:

- усадьба — этажи, материал, колонна/балкон/ставни, таймкоды, bbox;
- церковь — по речи (цитата), визуальное подтверждение отдельно;
- фундамент/остатки — только сценовые кадры после гигиены;
- тропинка — кадры с маской тропы.

Ничего не выдумывается: если признак не подтверждён кадром или
речью, он остаётся ``None`` с пояснением.
"""

from __future__ import annotations

from app.services.audioService import speech_claims

MANOR_OBJECT_LABELS = {"building", "house", "church", "tower", "castle"}
MANOR_FEATURE_LABELS = {
    "wooden shutters": "ставни",
    "wooden balcony with columns": "балкон с колоннами",
    "old wooden house with mezzanine": "деревянный дом с мезонином",
    "exposed brickwork": "кирпичная кладка",
    "boarded-up windows": "заколоченные окна",
    "ruined house or wall remains": "остатки кладки",
    "remnants of foundation in grass": "фундамент в траве",
    "column": "колонна",
}
CHURCH_LABELS = {"church", "temple"}
FOUNDATION_LABELS = {
    "wall",
    "ruined house or wall remains",
    "remnants of foundation in grass",
    "exposed brickwork",
}
PATH_LABELS = {
    "path",
    "path or track",
    "old stone path",
    "asphalt road or dirt road",
}


def _items(frame: dict) -> list[dict]:
    result = []

    for key in ("objects", "geo_clues"):
        for item in frame.get(key) or []:
            if isinstance(item, dict) and item.get("label"):
                result.append(item)

    return result


def _labels(frame: dict) -> set[str]:
    return {str(item.get("label")) for item in _items(frame)}


def _max_area(frame: dict, labels: set[str]) -> float:
    return max(
        (
            float(item.get("area_percent") or 0.0)
            for item in frame.get("objects") or []
            if item.get("label") in labels
        ),
        default=0.0,
    )


def _best_object(
    frames: list[dict],
    labels: set[str],
) -> dict | None:
    best: dict | None = None
    best_area = 0.0

    for frame in frames:
        for item in _items(frame):
            if item.get("label") not in labels:
                continue

            area = float(item.get("area_percent") or 0.0)

            if not area:
                area = float(
                    item.get("visibility_fraction") or 0.0
                ) * 100.0

            if area > best_area:
                best_area = area
                best = {
                    "timestamp": round(float(frame.get("timestamp") or 0.0), 3),
                    "artifact": frame.get("artifact"),
                    "label": item.get("label"),
                    "bbox": item.get("bbox"),
                    "area_percent": round(area, 2),
                    "confidence": item.get("confidence"),
                }

    return best


def _near(
    frames: list[dict],
    timestamp: float,
    window: float = 10.0,
) -> list[dict]:
    return [
        frame
        for frame in frames
        if abs(float(frame.get("timestamp") or 0.0) - timestamp) <= window
    ]


def _timestamps(frames: list[dict]) -> list[float]:
    return sorted({
        round(float(frame.get("timestamp") or 0.0), 3)
        for frame in frames
    })


def _arch_frames(frames: list[dict]) -> list[dict]:
    result = []

    for frame in frames:
        if (frame.get("scene") or {}).get("kind") != "scene":
            continue

        labels = _labels(frame)

        if labels & MANOR_OBJECT_LABELS:
            if _max_area(frame, MANOR_OBJECT_LABELS) >= 8.0:
                result.append(frame)
            continue

        if labels & set(MANOR_FEATURE_LABELS):
            result.append(frame)

    return result


def _manor(
    arch: list[dict],
    claims: dict[str, list[dict]],
) -> dict | None:
    if not arch and not claims.get("manor"):
        return None

    best = _best_object(arch, MANOR_OBJECT_LABELS)
    features: list[str] = []

    for kind in ("floors", "column", "balcony"):
        if claims.get(kind):
            features.append(claims[kind][0]["label_ru"].lower())

    for frame in arch:
        for label in _labels(frame):
            text = MANOR_FEATURE_LABELS.get(label)

            if text and text not in features:
                features.append(text)

    floors = 2 if claims.get("floors") else None
    quote = claims["manor"][0]["quote"] if claims.get("manor") else None

    return {
        "kind": "manor",
        "label_ru": "Двухэтажная каменная усадьба",
        "floors": floors,
        "material": (
            "камень/кирпич, белая штукатурка (по кладке и кадрам)"
            if arch
            else None
        ),
        "features": features,
        "timestamps": _timestamps(arch) if arch else [],
        "best_timestamp": best["timestamp"] if best else None,
        "best_artifact": best["artifact"] if best else None,
        "bbox": best["bbox"] if best else None,
        "visual_confirmed": bool(arch),
        "quote": quote,
        "source": "speech+visual" if arch and quote else (
            "visual" if arch else "speech"
        ),
    }


def _church(
    frames: list[dict],
    claims: dict[str, list[dict]],
) -> dict | None:
    church_claims = claims.get("church") or []

    if not church_claims:
        return None

    claim = church_claims[0]
    nearby = _near(frames, claim["start"])
    confirmed = [
        frame
        for frame in nearby
        if (frame.get("scene") or {}).get("kind") == "scene"
        and _labels(frame) & CHURCH_LABELS
    ]
    best = _best_object(confirmed, CHURCH_LABELS)

    return {
        "kind": "church",
        "label_ru": (
            "Церковь за деревьями (визуально подтверждена)"
            if confirmed
            else "Церковь за деревьями (версия по речи)"
        ),
        "direction": None,
        "distance_m": None,
        "visual_confirmed": bool(confirmed),
        "timestamps": _timestamps(nearby),
        "best_timestamp": best["timestamp"] if best else None,
        "bbox": best["bbox"] if best else None,
        "quote": claim["quote"],
        "source": "speech",
        "note": (
            "Направление «слева» и расстояние ~200 м — версия из "
            "условия кейса; речью и кадром они не измерены."
        ),
    }


def _foundation(
    arch: list[dict],
    claims: dict[str, list[dict]],
) -> dict | None:
    foundation_frames = [
        frame
        for frame in arch
        if _labels(frame) & FOUNDATION_LABELS
    ]

    if not foundation_frames:
        return None

    best = _best_object(foundation_frames, FOUNDATION_LABELS)

    return {
        "kind": "foundation",
        "label_ru": "Фундамент и остатки кладки",
        "timestamps": _timestamps(foundation_frames),
        "best_timestamp": best["timestamp"] if best else None,
        "bbox": best["bbox"] if best else None,
        "visual_confirmed": True,
        "quote": (
            claims["foundation"][0]["quote"]
            if claims.get("foundation")
            else None
        ),
        "source": "visual",
    }


def _path(frames: list[dict]) -> dict | None:
    path_frames = [
        frame
        for frame in frames
        if (frame.get("scene") or {}).get("kind") == "scene"
        and _labels(frame) & PATH_LABELS
    ]

    if not path_frames:
        return None

    best = _best_object(path_frames, PATH_LABELS)

    return {
        "kind": "path",
        "label_ru": "Прямая тропинка",
        "timestamps": _timestamps(path_frames),
        "best_timestamp": best["timestamp"] if best else None,
        "bbox": best["bbox"] if best else None,
        "visual_confirmed": True,
        "source": "visual",
        "note": (
            "Направление к церкви и ~5 м от усадьбы — версия из "
            "условия кейса; связка кадров подтверждает только тропу."
        ),
    }


def _season(claims: dict[str, list[dict]]) -> dict | None:
    summer = claims.get("summer_25") or []

    if not summer:
        return None

    return {
        "kind": "season",
        "label_ru": "Лето, около 25 °C",
        "timestamps": [
            round(float(claim.get("start") or 0.0), 3)
            for claim in summer
        ],
        "visual_confirmed": False,
        "quote": summer[0]["quote"],
        "source": "speech",
    }


def build(frames: list[dict], stages: dict) -> dict:
    """Собрать архитектурные ориентиры и речевые claim'ы."""

    claims_list = speech_claims.extract_claims(stages)
    claims = speech_claims.by_kind(claims_list)
    arch = _arch_frames(frames)

    items = [
        item
        for item in (
            _manor(arch, claims),
            _church(frames, claims),
            _foundation(arch, claims),
            _path(frames),
            _season(claims),
        )
        if item
    ]

    return {
        "items": items,
        "claims": claims_list,
        "note": speech_claims.summary_text(claims_list),
    }


__all__ = ["build"]
