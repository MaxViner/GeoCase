"""P1 (TZ 3.3): фено-таблица видов — curve-зоны и маски цветения."""

from __future__ import annotations

from app.core.zone.resolver import resolve
from app.core.zone.schema import normalize_zone
from app.services.visualAnalysisService.weakClues.pheno_species import (
    bloom_hint_from_metrics,
    species_curve_zone,
    species_table,
    species_window,
)


def _band(lat_min, lat_max, lon_min, lon_max, **extra):
    return normalize_zone({
        "kind": "band",
        "geometry": {
            "lat_min": lat_min,
            "lat_max": lat_max,
            "lon_min": lon_min,
            "lon_max": lon_max,
        },
        "source_table": "test:band",
        **extra,
    })


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
}


def test_table_loads():
    table = species_table()

    assert table is not None
    assert "Padus avium" in table["species"]
    assert "Tilia cordata" in table["species"]


def test_cherry_flowering_gives_narrow_band():
    """Цветение черёмухи 5 мая → полоса 54–56°, окно ~2 недели."""

    band = species_window("Padus avium", "flowering", "2026-05-05")

    assert band is not None
    assert band["lat_min"] == 54.0
    assert band["lat_max"] == 56.0
    assert band["lat_max"] - band["lat_min"] <= 2.0

    start, end = band["window"]
    assert start.startswith("2026-04") or start.startswith("2026-05")
    assert end.startswith("2026-05")


def test_species_narrows_harder_than_general_phase():
    """Видовое цветение сужает сильнее, чем общая фаза (приёмка ТЗ)."""

    zone = species_curve_zone(
        "Padus avium", "flowering", "2026-05-10",
        confidence=0.6,
    )

    assert zone is not None
    assert zone["kind"] == "curve"

    # Общая фаза full_leaf для ЦФО — полоса 54–58 (4°).
    general = _band(54.0, 58.0, 30.0, 40.0)
    state = resolve([general, normalize_zone(zone)], CONTEXT)

    assert state["narrowed"] is True
    # Пересечение уже общей полосы: видовая кривая режет широту.
    assert state["area_km2"] < 440_000  # 4° × 10° ≈ 440 тыс. км²

    # Полоса из видовой кривой уже 4° общей фазы.
    band = zone["geometry"]["band"]
    assert band["lat_max"] - band["lat_min"] < 4.0


def test_lime_flowering_is_july():
    """Липа цветёт в июле: майская дата не даёт зону, июльская — 54–57°."""

    assert species_window("Tilia cordata", "flowering", "2026-05-10") is None

    july = species_window("Tilia cordata", "flowering", "2026-07-03")

    assert july is not None
    # Начало июля накрывает полосы 54–55 (06-22…07-05), 55–56 и
    # 56–57: это 3°, что уже общей летней фазы (54–58°).
    assert july["lat_min"] == 54.0
    assert july["lat_max"] == 57.0

    late = species_window("Tilia cordata", "flowering", "2026-07-12")

    assert late is not None
    assert late["lat_min"] >= 56.0


def test_curve_zone_has_time_window():
    """Curve-зона несёт и широту, и окно дат (пара ISO)."""

    zone = species_curve_zone(
        "Syringa vulgaris", "flowering", "2026-05-20",
    )

    assert zone is not None
    assert zone["time_window"] is not None
    assert len(zone["time_window"]) == 2
    assert zone["time_window"][0] <= "2026-05-20" <= zone["time_window"][1]


def test_bloom_hint_from_white_flowers():
    """Белая цветочная маска → подсказка черёмуха/тёрн."""

    hints = bloom_hint_from_metrics(
        {"flower_white": 4.0, "flower_yellow": 0.0, "flower_pink": 0.0},
        "2026-05-08",
    )

    species = {h["species"] for h in hints}

    assert "Padus avium" in species
    assert all(h["confidence"] <= 0.8 for h in hints)


def test_bloom_hint_empty_without_mask():
    """Нет цветочных масок — нет подсказок (ворота ложных зон)."""

    hints = bloom_hint_from_metrics(
        {"flower_white": 0.1, "flower_yellow": 0.2, "flower_pink": 0.0},
        "2026-05-08",
    )

    assert hints == []


def test_bloom_clues_build_curve_zones():
    """_bloom_clues собирает улики с details.zone kind=curve."""

    from app.services.visualAnalysisService.weakClues.service import _bloom_clues

    clues = _bloom_clues(
        {
            "frames": [
                {"metrics": {"flower_white": 5.0}},
                {"metrics": {"flower_white": 4.0}},
            ],
        },
        "2026-05-08",
        60.0,
    )

    assert clues

    for clue in clues:
        assert clue["kind"] == "phenology"
        zone = clue["details"]["zone"]
        assert zone["kind"] == "curve"
        assert zone["geometry"]["family"] == "phenology"
