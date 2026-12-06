"""P1 (TZ 3.4): OCR-региональные маркеры → polygon-зона субъекта."""

from __future__ import annotations

from app.core.zone.resolver import build_zones, resolve
from app.core.zone.schema import zone_from_evidence
from app.services.geoInspectorService.geo import extract_text_evidence
from app.services.geoInspectorService.regional import (
    MIN_OCR_CONFIDENCE,
    marker_zone,
    parse_regional_markers,
)


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
}


def test_vehicle_code_69_narrows_to_tver():
    """Номер 69-го региона сужает до Тверской области."""

    markers = parse_regional_markers("А123ВС69", ocr_confidence=0.7)
    tver = [m for m in markers if m["kind"] == "vehicle_code"]

    assert len(tver) == 1
    assert tver[0]["subject"] == "Тверская область"
    assert tver[0]["code"] == "69"


def test_postal_prefix_172_narrows_to_tver():
    """Почтовый индекс 172xxx → Тверская область."""

    markers = parse_regional_markers("индекс 172345", ocr_confidence=0.7)
    postal = [m for m in markers if m["kind"] == "postal"]

    assert len(postal) == 1
    assert postal[0]["subject"] == "Тверская область"


def test_phone_code_maps_to_subject():
    """Телефонный код 482 → Тверская область."""

    markers = parse_regional_markers("тел. +74822334455", ocr_confidence=0.7)
    phone = [m for m in markers if m["kind"] == "phone_code"]

    assert phone
    assert phone[0]["subject"] == "Тверская область"


def test_blurred_frame_does_not_trigger_zone():
    """Смазанный кадр (низкая уверенность OCR) не заводит зону."""

    assert parse_regional_markers(
        "А123ВС69", ocr_confidence=MIN_OCR_CONFIDENCE - 0.1
    ) == []
    assert parse_regional_markers("А123ВС69", ocr_confidence=0.2) == []


def test_region_marker_builds_polygon_zone():
    """Маркер → зона kind=polygon с bbox субъекта."""

    marker = parse_regional_markers("А123ВС69", ocr_confidence=0.7)[0]
    zone = zone_from_evidence({
        "type": "region_code",
        "confidence": 0.7,
        "details": {
            "zone_geometry": marker_zone(marker)["geometry"],
            "subject": marker["subject"],
            "source_table": "region_codes:vehicle",
        },
    })

    assert zone is not None
    assert zone["kind"] == "polygon"
    assert zone["source_table"] == "region_codes:vehicle"


def test_region_zone_narrows_area():
    """Polygon региона режет область поиска (приёмка ТЗ)."""

    marker = parse_regional_markers("А123ВС69", ocr_confidence=0.7)[0]
    zone = marker_zone(marker)
    state = resolve([zone], CONTEXT)

    assert state["narrowed"] is True
    # Тверская ~2.5°×7.6° ≈ 128 тыс. км², меньше априора 4°×10° ≈ 440 тыс.
    assert state["area_km2"] is not None
    assert state["area_km2"] < 440_000
    assert state["area_km2"] > 50_000


def test_region_code_independent_of_other_channels():
    """Зона региона заводится независимо от остальных каналов."""

    ev = extract_text_evidence("А123ВС69", "ocr")
    rc = [e for e in ev if e["kind"] == "region_code"]

    zones = build_zones(rc, CONTEXT)

    assert len(zones) == 1
    assert zones[0]["kind"] == "polygon"


def test_unknown_code_gives_no_marker():
    """Неизвестный код региона не заводит маркер."""

    # Код 01 отсутствует в справочнике.
    markers = parse_regional_markers("А123ВС01", ocr_confidence=0.9)

    assert all(m["kind"] != "vehicle_code" for m in markers)
