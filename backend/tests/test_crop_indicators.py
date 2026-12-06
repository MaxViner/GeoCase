"""P1 (TZ 3.2): индикаторы культур → polygon/band-ареал вместо полосы."""

from __future__ import annotations

from app.core.zone.resolver import build_zones, resolve, zone_ll
from app.core.zone.schema import zone_from_evidence
from app.services.visualAnalysisService.weakClues.ranges import (
    crop_indicator_zone,
    indicator_for_label,
    range_geometry,
)


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
}


def test_vineyard_is_polygon_south_of_55():
    """Виноградник → полигон южнее ~55°."""

    geom = range_geometry("Vitis vinifera")

    assert geom is not None
    assert geom["kind"] == "polygon"
    assert geom["strong"] is True

    lats = [p[1] for p in geom["geometry"]["coordinates"][0]]
    assert max(lats) <= 55.0


def test_vineyard_clue_builds_polygon_zone():
    """Улика Vitis vinifera → polygon-зона через contract implies.zone."""

    zone = zone_from_evidence({
        "type": "tree_species",
        "details": {"scientific": "Vitis vinifera"},
        "implies": {
            "zone": {
                "kind": "polygon",
                "geometry": range_geometry("Vitis vinifera")["geometry"],
                "source_table": "crop:Виноградник",
            },
        },
        "weight": 0.5,
    })

    assert zone is not None
    assert zone["kind"] == "polygon"


def test_vineyard_north_candidate_penalized():
    """Северный кандидат (60°) вне виноградника → отрицательный вклад."""

    geom = range_geometry("Vitis vinifera")
    zone = zone_from_evidence({
        "type": "tree_species",
        "details": {"scientific": "Vitis vinifera"},
        "implies": {
            "zone": {
                "kind": "polygon",
                "geometry": geom["geometry"],
                "source_table": "crop:Виноградник",
            },
        },
        "weight": 0.5,
    })

    state = resolve([zone], CONTEXT)

    north, north_info = zone_ll([60.0, 61.0, 36.0, 38.0], state, CONTEXT)
    south, south_info = zone_ll([48.0, 50.0, 36.0, 38.0], state, CONTEXT)

    assert north < 0, f"север должен штрафоваться: {north_info}"
    assert south > 0, f"юг должен поддерживаться: {south_info}"


def test_flax_indicator_for_label():
    """Метка 'flax field' → индикатор льна (север)."""

    data = indicator_for_label("flax field")

    assert data is not None
    assert data["direction"] == "north"


def test_crop_indicator_zone_for_rye():
    """Рожь → зона с северным ограничением (polygon или band)."""

    zone = crop_indicator_zone("rye field", confidence=0.4)

    assert zone is not None
    assert zone["kind"] in ("polygon", "band")

    if zone["kind"] == "polygon":
        lats = [p[1] for p in zone["geometry"]["coordinates"][0]]
        assert max(lats) >= 60.0
    else:
        assert zone["geometry"]["lat_max"] >= 60.0


def test_ranges_fallback_to_tree_band():
    """Дикий вид без индикатора → band из TREE_SPECIES."""

    geom = range_geometry("Betula pendula")

    assert geom is not None
    assert geom["kind"] == "band"


def test_build_zones_from_vineyard_evidence():
    """build_zones собирает polygon из улики виноградника."""

    evidence = [{
        "type": "tree_species",
        "details": {"scientific": "Vitis vinifera"},
        "implies": {
            "zone": {
                "kind": "polygon",
                "geometry": range_geometry("Vitis vinifera")["geometry"],
            },
        },
        "weight": 0.5,
    }]

    zones = build_zones(evidence, CONTEXT)

    assert len(zones) == 1
    assert zones[0]["kind"] == "polygon"


def test_vineyard_intersection_with_north_band_is_empty():
    """Виноградник ∩ северная полоса (58–60°) → конфликт, не пустота."""

    from app.core.zone.schema import normalize_zone

    vine = zone_from_evidence({
        "type": "tree_species",
        "implies": {
            "zone": {
                "kind": "polygon",
                "geometry": range_geometry("Vitis vinifera")["geometry"],
            },
        },
        "weight": 0.5,
    })
    north_band = normalize_zone({
        "kind": "band",
        "geometry": {"lat_min": 58.0, "lat_max": 60.0, "lon_min": 30.0, "lon_max": 40.0},
        "confidence": 0.5,
    })

    state = resolve([vine, north_band], CONTEXT)

    # Пустое пересечение → zone_conflict, а не пустая область.
    assert state["conflict"] is True or state["area_km2"] is None


def test_site_clues_crop_indicator_builds_polygon():
    """Метка детектора 'vineyard rows' → polygon через site_clues."""

    from app.services.visualAnalysisService.weakClues.site_clues import clues_from_geo

    clues = clues_from_geo([{
        "label": "vineyard rows",
        "type": "crop_indicator",
        "label_ru": "Ряды виноградника",
        "max_confidence": 0.7,
        "frame_count": 3,
    }], duration=60.0)

    assert clues
    assert clues[0]["kind"] == "tree_species"
    assert clues[0]["details"]["scientific"] == "Vitis vinifera"

    zone = zone_from_evidence(clues[0])

    assert zone is not None
    assert zone["kind"] == "polygon"
