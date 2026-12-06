"""P1 (TZ 3.1): солнечный канал — обратная задача и азимут-проверка."""

from __future__ import annotations

from app.core.zone.schema import zone_from_evidence
from app.services.geoInspectorService.geoResearch.research import solar_position
from app.services.visualAnalysisService.weakClues.service import _sun_clues
from app.services.visualAnalysisService.weakClues.solar import (
    azimuth_consistency,
    latitude_from_sun,
    sun_zone,
)


def test_latitude_recovered_within_three_degrees():
    """Прямая задача NOAA → обратная: широта в пределах ±3°."""

    latitude = 56.5
    longitude = 35.0
    day = "2026-05-05"
    time_value = "11:30"

    direct = solar_position(latitude, longitude, day, time_value, utc_offset=3)

    assert direct is not None
    altitude = direct["sun_elevation_deg"]
    azimuth = direct["sun_azimuth_deg"]

    assert altitude > 0, "солнце должно быть над горизонтом"

    result = latitude_from_sun(
        125,  # день года для 5 мая
        altitude,
        azimuth,
    )

    assert result["solutions"], "обратная задача должна дать решения"
    assert any(
        abs(solution - latitude) <= 3.0
        for solution in result["solutions"]
    ), f"ожидали ≈{latitude}, получили {result['solutions']}"
    assert result["lat_min"] <= latitude <= result["lat_max"]


def test_low_sun_in_june_excludes_high_latitudes():
    """Низкое солнце в июне отсекает высокие широты (ТЗ 3.1)."""

    # 21 июня (δ ≈ +23.4°), полдень, солнце на юге, h = 55°.
    # Полуденная высота: h = 90 − φ + δ → φ ≈ 58.4°.
    # На 65° с.ш. максимум в июне ≈ 48° — несовместимо.
    noon = latitude_from_sun(172, 55.0, 180.0)

    assert len(noon["solutions"]) == 1
    assert abs(noon["solutions"][0] - 58.5) <= 0.2, noon
    assert noon["lat_min"] > 50.0
    assert noon["lat_max"] < 65.0


def test_altitude_without_azimuth_is_not_a_zone():
    """Высота без азимута не задаёт широту: зона не заводится."""

    result = latitude_from_sun(172, 55.0, None)

    assert result["solutions"] == []
    assert result["lat_min"] is None
    assert sun_zone("2026-06-21", 55.0, None) is None


def test_azimuth_check_rejects_mirrored_candidate():
    """Зеркальный кандидат (азимут +180°) отсекается."""

    good = azimuth_consistency(95.0, 100.0, tolerance_deg=30.0)
    mirrored = azimuth_consistency(275.0, 100.0, tolerance_deg=30.0)

    assert good["consistent"] is True
    assert good["delta_deg"] < 30.0
    assert mirrored["consistent"] is False
    assert mirrored["delta_deg"] > 150.0


def test_sun_zone_from_clue_builds_band():
    """Зона солнца попадает в zone_from_evidence как полоса."""

    zone = sun_zone("2026-05-05", 40.0, 130.0)

    assert zone is not None
    assert zone["kind"] == "band"
    assert zone["source_table"] == "solar:NOAA"

    built = zone_from_evidence({
        "type": "sun",
        "details": {
            "zone": zone,
            "altitude_deg": 40.0,
            "azimuth_deg": 130.0,
        },
        "weight": 0.4,
    })

    assert built is not None
    assert built["kind"] == "band"
    assert built["geometry"]["lat_min"] < built["geometry"]["lat_max"]


def test_sun_clue_carries_zone_and_band():
    """_sun_clues добавляет details.zone и latitude_band."""

    clues = _sun_clues({
        "sun": {
            "altitude_deg": 40.0,
            "azimuth_deg": 130.0,
            "date": "2026-05-05",
            "confidence": 0.5,
        },
    }, duration=120.0)

    assert len(clues) == 1
    details = clues[0]["details"]
    assert details.get("zone") is not None
    band = details.get("latitude_band")

    assert band is not None
    # 5 мая, h=40°, A=130° → ≈56–57° с.ш. (полоса ±3°)
    assert band[0] < 57.5 < band[1], band


def test_sun_without_altitude_gives_no_zone():
    """Без высоты обратная задача не решается — зоны нет."""

    clues = _sun_clues({
        "sun": {
            "azimuth_deg": 120.0,
            "confidence": 0.4,
        },
    }, duration=60.0)

    assert len(clues) == 1
    assert clues[0]["details"].get("zone") is None
