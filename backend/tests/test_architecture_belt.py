"""P1 (TZ 3.5): архитектурный пояс — стиль/материал → band-зона."""

from __future__ import annotations

from app.core.zone.resolver import resolve, zone_ll
from app.core.zone.schema import normalize_zone, zone_from_evidence
from app.services.visualAnalysisService.weakClues.architecture import (
    architecture_belts,
    architecture_zone,
    belt_for_style,
)


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
}


def test_belts_table_loads():
    belts = architecture_belts()

    assert "central_russia" in belts
    assert "south_russia" in belts


def test_belt_for_style_mezzanine():
    """Мезонин → пояс «Центр Европейской России»."""

    belt = belt_for_style("old wooden house with mezzanine")

    assert belt is not None
    assert belt["belt"] == "central_russia"
    assert belt["band"][0] <= 56 <= belt["band"][1]


def test_estate_frame_confirms_central_belt():
    """Кадры усадьбы (кладка+балкон+ставни) → центр, не противоречит полосе."""

    zone = architecture_zone([
        "exposed brickwork",
        "wooden balcony with columns",
        "wooden shutters",
    ])

    assert zone is not None
    assert zone["kind"] == "band"
    # Центральный пояс накрывает 54–58 (априор ЦФО).
    assert zone["geometry"]["lat_min"] <= 54.5
    assert zone["geometry"]["lat_max"] >= 57.5


def test_adobe_house_is_south():
    """Саманный дом → южный пояс (44–52°)."""

    zone = architecture_zone(["adobe house"])

    assert zone is not None
    assert zone["geometry"]["lat_max"] <= 52.5


def test_architecture_zone_north_candidate_penalized():
    """Южный пояс (саман) штрафует северного кандидата."""

    zone = architecture_zone(["adobe house"])
    state = resolve([normalize_zone(zone)], CONTEXT)

    north, north_info = zone_ll([56.0, 57.0, 36.0, 38.0], state, CONTEXT)
    south, south_info = zone_ll([47.0, 49.0, 36.0, 38.0], state, CONTEXT)

    assert north < 0, north_info
    assert south > 0, south_info


def test_no_building_labels_no_zone():
    """Нет строительных меток — нет зоны."""

    assert architecture_zone([]) is None
    assert architecture_zone(["river or stream"]) is None


def test_site_clues_emits_architecture():
    """clues_from_geo добавляет kind=architecture при стройке."""

    from app.services.visualAnalysisService.weakClues.site_clues import clues_from_geo

    clues = clues_from_geo([{
        "label": "old wooden house with mezzanine",
        "type": "building_ruin",
        "label_ru": "Старый деревянный дом с мезонином",
        "max_confidence": 0.6,
        "frame_count": 4,
    }], duration=60.0)

    arch = [c for c in clues if c["kind"] == "architecture"]

    assert len(arch) == 1
    assert arch[0]["details"]["zone"]["kind"] == "band"
