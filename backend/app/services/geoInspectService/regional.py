"""OCR-региональные маркеры: код номера, почтовый индекс, телефон → субъект.

TZ_ZONE_CHANNELS 3.4:
- справочник «сигнатура → субъект» (код региона, почтовый индекс, телефон);
- порог уверенности OCR: смазанный текст не заводит зону;
- зона — polygon (bbox субъекта).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# Путь к справочнику (внутри app/ — попадает в Docker).
_REF_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "region_codes.json"
)

# Порог уверенности OCR: ниже — не заводить маркер.
MIN_OCR_CONFIDENCE = 0.45

# Кэш справочника (загружается один раз при первом вызове).
_reference: dict | None = None

# Автокод: X123YY77 (2 цифры) или X123YY777 (3 цифры).
_LICENSE_RE = re.compile(
    r"\b[АВЕКМНОРСТУХ]\s?\d{3}\s?[АВЕКМНОРСТУХ]{2}\s?\d{2,3}\b"
)

# Почтовый индекс: 6 цифр.
_POSTAL_RE = re.compile(r"\b\d{6}\b")

# Телефонный код: +7 XXX / 8 XXX (3-4 цифры), далее ещё цифры номера.
_PHONE_RE = re.compile(r"(?:\+7|007|8)\s*\(?(\d{3,4})")


def _load_reference() -> dict | None:
    """Загрузить справочник кодов регионов (кэш на процесс)."""

    global _reference

    if _reference is not None:
        return _reference

    try:
        _reference = json.loads(_REF_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _reference = None

    return _reference


def _bbox_polygon(
    lat_min: float,
    lat_max: float,
    lon_min: float,
    lon_max: float,
) -> dict:
    """GeoJSON Polygon для bbox."""

    return {
        "type": "Polygon",
        "coordinates": [[
            [lon_min, lat_min],
            [lon_max, lat_min],
            [lon_max, lat_max],
            [lon_min, lat_max],
            [lon_min, lat_min],
        ]],
    }


def _safe_number(value: str) -> int | None:
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def parse_regional_markers(
    text: str,
    ocr_confidence: float | None = None,
) -> list[dict[str, Any]]:
    """Распознать региональные маркеры в тексте.

    Возвращает список маркеров:
    {kind: "vehicle_code"|"postal"|"phone", code, subject, bbox, confidence}

    Если ocr_confidence < MIN_OCR_CONFIDENCE — пустой список (ворота).
    """

    if ocr_confidence is not None and ocr_confidence < MIN_OCR_CONFIDENCE:
        return []

    effective_conf = ocr_confidence if ocr_confidence is not None else 0.6

    ref = _load_reference()

    if not ref:
        return []

    markers: list[dict] = []
    seen: set[str] = set()

    def _add(marker: dict) -> None:
        key = f"{marker['kind']}:{marker['code']}"
        if key in seen:
            return
        seen.add(key)
        markers.append(marker)

    # --- Автокод ---
    for match in _LICENSE_RE.finditer(text):
        plate = match.group(0)
        digits = re.sub(r"\D", "", plate)
        vehicle_codes = ref.get("vehicle_codes", {})
        code = None
        subject = None

        # Код региона — последние 2-3 цифры номера.
        for width in (2, 3):
            if len(digits) > width:
                candidate = digits[-width:]

                if candidate in vehicle_codes:
                    code = candidate
                    subject = vehicle_codes[candidate]
                    break

        subject_data = ref.get("subjects", {}).get(subject)

        if subject_data and "bbox" in subject_data:
            b = subject_data["bbox"]
            _add({
                "kind": "vehicle_code",
                "code": code,
                "subject": subject,
                "plate": plate,
                "bbox": b,
                "confidence": effective_conf,
                "source_table": "region_codes:vehicle",
            })

    # --- Почтовый индекс ---
    for match in _POSTAL_RE.finditer(text):
        idx = match.group(0)
        for prefix_len in (3, 2, 1):
            prefix = idx[:prefix_len]
            subject = ref.get("postal_prefixes", {}).get(prefix)

            if subject:
                subj_data = ref.get("subjects", {}).get(subject)

                if subj_data and "bbox" in subj_data:
                    b = subj_data["bbox"]
                    _add({
                        "kind": "postal",
                        "code": idx,
                        "subject": subject,
                        "prefix": prefix,
                        "bbox": b,
                        "confidence": effective_conf,
                        "source_table": "region_codes:postal",
                    })
                break

    # --- Телефонный код ---
    phone_codes = ref.get("phone_codes", {})

    for match in _PHONE_RE.finditer(text):
        # Жадный захват даёт до 4 цифр; код может быть 3- или 4-значный.
        captured = match.group(1)
        subject = None
        code = None

        for width in (4, 3):
            candidate = captured[:width]

            if candidate in phone_codes:
                subject = phone_codes[candidate]
                code = candidate
                break

        if not subject:
            continue

        subject_data = ref.get("subjects", {}).get(subject)

        if subject_data and "bbox" in subject_data:
            b = subject_data["bbox"]
            _add({
                "kind": "phone_code",
                "code": code,
                "subject": subject,
                "bbox": b,
                "confidence": effective_conf,
                "source_table": "region_codes:phone",
            })

    return markers


def marker_zone(marker: dict) -> dict | None:
    """Собрать зону kind=polygon из маркера."""

    bbox = marker.get("bbox")

    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return None

    lat_min, lat_max, lon_min, lon_max = bbox

    return {
        "kind": "polygon",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [lon_min, lat_min],
                [lon_max, lat_min],
                [lon_max, lat_max],
                [lon_min, lat_max],
                [lon_min, lat_min],
            ]],
        },
        "time_window": None,
        "confidence": marker.get("confidence", 0.3),
        "source_table": marker.get("source_table", "region_codes"),
        "implies": {
            "region": [lat_min, lat_max],
            "region_bbox": [lat_min, lat_max, lon_min, lon_max],
            "notes": f"{marker.get('subject', '')}: {marker.get('kind', '')} {marker.get('code', '')}",
        },
        "label": f"Регион: {marker.get('subject', '')}",
        "hard": False,
    }


__all__ = [
    "parse_regional_markers",
    "marker_zone",
    "MIN_OCR_CONFIDENCE",
]
