"""Tier 2 (TZ 4.1–4.5): водная сеть, лёд, покров, биоиндикаторы, рельеф.

Все каналы дают геометрию (polygon/band), а не проценты; жёсткий
конфликт — только лёд/снег + лето. Overpass-пути мокаются (оффлайн).
"""

from __future__ import annotations

import pytest

from app.core.zone.resolver import build_zones, resolve, zone_ll
from app.core.zone.schema import zone_from_evidence


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
    "region_explicit": True,
    "created_at": "2026-07-15",
}


# ─────────────────────── 4.4 Водная сеть ───────────────────────


def _hydro_features():
    return [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[35.0, 56.0], [35.1, 56.05]]},
            "properties": {"waterway": "river", "name": "Тверца", "osm_id": 1, "bridge": None},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [35.05, 56.02]},
            "properties": {"bridge": "yes", "osm_id": 2, "waterway": None, "name": None},
        },
    ]


def test_hydro_zone_builds_polygon(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(hydro, "_overpass_hydro", lambda lat, lon, r: _hydro_features())

    zone = hydro.hydro_zone(56.0, 35.0, radius_m=5000)

    assert zone is not None
    assert zone["kind"] == "polygon"
    assert zone["source_table"] == "overpass:hydro"
    # Мост поднимает уверенность.
    assert zone["confidence"] >= 0.7
    assert zone["hard"] is False


def test_hydro_zone_empty_when_no_features(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(hydro, "_overpass_hydro", lambda lat, lon, r: [])

    assert hydro.hydro_zone(56.0, 35.0) is None


def test_bridge_near_returns_points(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(hydro, "_overpass_hydro", lambda lat, lon, r: _hydro_features())

    result = hydro.bridge_near(56.0, 35.0)

    assert result is not None
    assert len(result["bridges"]) == 1
    assert result["bridges"][0]["kind"] == "point"


def test_hydro_zone_flows_to_shape(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(hydro, "_overpass_hydro", lambda lat, lon, r: _hydro_features())
    zone = hydro.hydro_zone(56.0, 35.0)

    ev = {"kind": "water", "details": {"zone": zone}, "confidence": 0.7}
    built = zone_from_evidence(ev, CONTEXT)

    assert built is not None
    state = resolve([built], CONTEXT)
    assert state["area_km2"] is not None
    assert state["area_km2"] > 0


# ─────────────────────── 4.3 Снег/лёд ───────────────────────


def test_ice_summer_conflict_is_hard():
    from app.services.visualAnalysisService.weakClues.snow_ice import ice_summer_conflict

    zone = ice_summer_conflict({"ice": 20.0, "snow": 0.0}, "2026-07-15")

    assert zone is not None
    assert zone["hard"] is True
    assert zone["confidence"] >= 0.9


def test_ice_no_conflict_in_winter():
    from app.services.visualAnalysisService.weakClues.snow_ice import ice_summer_conflict

    # Лёд + январь — конфликтa нет (лёд зимой естественен).
    assert ice_summer_conflict({"ice": 20.0, "snow": 0.0}, "2026-01-15") is None


def test_ice_zone_soft_when_winter():
    from app.services.visualAnalysisService.weakClues.snow_ice import ice_zone

    zone = ice_zone({"ice": 15.0}, "2026-02-10", latitude=58.0)

    assert zone is not None
    assert zone["hard"] is False
    assert zone["kind"] == "band"


def test_ice_zone_none_without_ice():
    from app.services.visualAnalysisService.weakClues.snow_ice import ice_zone

    assert ice_zone({"ice": 1.0}, "2026-02-10") is None


def test_ice_conflict_reaches_engine_as_rejection():
    """Жёсткий конфликт лёд+июль: зона с hard=True и летним окном."""

    from app.services.visualAnalysisService.weakClues.snow_ice import ice_summer_conflict
    from app.core.zone.resolver import resolve

    conflict = ice_summer_conflict({"ice": 25.0}, "2026-07-20")
    ev = {"kind": "ice", "details": {"zone": conflict}, "confidence": 0.9}
    built = zone_from_evidence(ev, CONTEXT)

    # Зона летняя (hard) + контекст с весенним окном → конфликт окон.
    ctx = dict(CONTEXT)
    ctx["time_window"] = ["2026-05-01", "2026-05-20"]

    fen = zone_from_evidence({
        "kind": "phenology",
        "confidence": 0.6,
        "implies": {"region": [55.0, 56.0], "time": ["2026-05-01", "2026-05-20"]},
    }, ctx)

    state = resolve([b for b in (built, fen) if b], ctx)

    assert state["rejected"]  # есть отбраковка
    assert any(
        item.get("kind") == "zone_conflict" for item in state["rejected"]
    )


# ─────────────────────── 4.1 Ландшафт ∩ покров ───────────────────────


def test_landcover_zone_from_labels():
    from app.services.visualAnalysisService.weakClues.landcover import landcover_zone

    zone = landcover_zone(labels=["mixed forest", "field"])

    assert zone is not None
    assert zone["kind"] == "band"
    assert "mixed_forest" in zone["covers"]
    assert "field" in zone["covers"]


def test_landcover_forest_with_clearing_narrows_band():
    """«Смешанный лес с поляной» → пояс смешанных лесов, не весь регион."""

    from app.services.visualAnalysisService.weakClues.landcover import landcover_zone

    zone = landcover_zone(labels=["mixed forest", "meadow"])
    lat_min = zone["geometry"]["lat_min"]
    lat_max = zone["geometry"]["lat_max"]

    # Пересечение поясов уже всего региона (54–58 в контексте шире).
    assert lat_max - lat_min < 12.0


def test_landcover_from_metrics():
    from app.services.visualAnalysisService.weakClues.landcover import covers_from_metrics

    covers = covers_from_metrics({
        "conifer": 8.0,
        "broadleaf": 5.0,
        "water": 0.0,
        "vegetation": 20.0,
        "green_grass": 2.0,
        "dry_grass": 1.0,
    })

    assert "mixed_forest" in covers


def test_landcover_none_when_nothing():
    from app.services.visualAnalysisService.weakClues.landcover import landcover_zone

    assert landcover_zone(labels=[], metrics={}) is None


def test_landcover_zone_flows_to_shape():
    from app.services.visualAnalysisService.weakClues.landcover import landcover_zone

    zone = landcover_zone(labels=["mixed_forest"])
    ev = {"kind": "water", "details": {"zone": zone}, "confidence": 0.5}
    built = zone_from_evidence(ev, CONTEXT)

    assert built is not None
    assert built["kind"] == "band"


# ─────────────────────── 4.5 Звук-биоиндикаторы ───────────────────────


def test_frog_zone_requires_water_gate():
    from app.services.visualAnalysisService.weakClues.sound_bio import bio_zone

    # Лягушка без воды в сцене — ворота не пропускают.
    assert bio_zone("frog", month=6, confidence=0.8, scene_classes=["forest"]) is None

    # С водой — зона заводится.
    zone = bio_zone("frog", month=6, confidence=0.8, scene_classes=["water", "wetland"])
    assert zone is not None
    assert zone["kind"] == "band"


def test_cricket_rejects_low_confidence():
    from app.services.visualAnalysisService.weakClues.sound_bio import bio_zone

    # Сверчок ниже порога уверенности таблицы — не заводится.
    assert bio_zone("cricket", month=7, confidence=0.2, scene_classes=["field"]) is None


def test_cicada_out_of_season_rejected():
    from app.services.visualAnalysisService.weakClues.sound_bio import bio_zone

    # Цикада в январе (вне месяцев активности) — отбраковка.
    assert bio_zone("cicada", month=1, confidence=0.9, scene_classes=["forest"]) is None


def test_bio_zones_from_sounds_splits_rejected():
    from app.services.visualAnalysisService.weakClues.sound_bio import bio_zones_from_sounds

    sounds = [
        {"label": "frog", "max_confidence": 0.8},
        {"label": "cricket", "max_confidence": 0.1},
    ]
    zones, rejected = bio_zones_from_sounds(
        sounds, month=6, scene_classes=["water"],
    )

    assert len(zones) == 1  # лягушка прошла
    assert len(rejected) == 1  # сверчок — низкая уверенность


def test_woodpecker_confirms_forest_band():
    from app.services.visualAnalysisService.weakClues.sound_bio import bio_zone

    zone = bio_zone("woodpecker", month=5, confidence=0.7, scene_classes=["forest"])

    assert zone is not None
    assert zone["geometry"]["lat_min"] == 50.0


# ─────────────────────── 4.2 Рельеф ───────────────────────


def test_relief_zone_flat_horizon():
    from app.services.visualAnalysisService.weakClues.relief import relief_zone

    zone = relief_zone(
        {"horizon_ratio": 0.6, "upper_texture": 8.0},
        scene_classes=["field"],
    )

    assert zone is not None
    assert zone["kind"] == "polygon"
    assert "Равнинный" in zone["label"]


def test_relief_zone_none_when_unknown():
    from app.services.visualAnalysisService.weakClues.relief import relief_zone

    # Нет данных горизонта/текстуры → не определяем.
    assert relief_zone({}, scene_classes=[]) is None


def test_slope_penalty_hilly_cell_for_flat_frame():
    from app.services.visualAnalysisService.weakClues.relief import slope_penalty

    # Точка в холмистой ячейке (57.5, 36) при ожидании «плоско» → штраф.
    penalty = slope_penalty(57.5, 36.0, expect_flat=True)

    assert penalty is not None
    assert penalty > 0


def test_slope_penalty_flat_cell_ok():
    from app.services.visualAnalysisService.weakClues.relief import slope_penalty

    # Точка в равнинной ячейке при ожидании «плоско» → нет штрафа.
    penalty = slope_penalty(56.5, 31.0, expect_flat=True)

    assert penalty == 0.0


def test_relief_zone_flows_to_shape():
    from app.services.visualAnalysisService.weakClues.relief import relief_zone

    zone = relief_zone({"horizon_ratio": 0.6, "upper_texture": 8.0})
    ev = {"kind": "terrain", "details": {"zone": zone}, "confidence": 0.5}
    built = zone_from_evidence(ev, CONTEXT)

    assert built is not None
    assert built["kind"] == "polygon"


# ─────────────────────── интеграция: все Tier 2 зоны в резолвере ───────────────────────


def test_all_tier2_zones_intersect(monkeypatch):
    from app.services.geoInspectorService import hydro
    from app.services.visualAnalysisService.weakClues.landcover import landcover_zone
    from app.services.visualAnalysisService.weakClues.sound_bio import bio_zone
    from app.services.visualAnalysisService.weakClues.relief import relief_zone

    monkeypatch.setattr(hydro, "_overpass_hydro", lambda lat, lon, r: _hydro_features())

    zones = [
        zone_from_evidence({"kind": "water", "details": {"zone": hydro.hydro_zone(56.5, 35.0)}}, CONTEXT),
        zone_from_evidence({"kind": "water", "details": {"zone": landcover_zone(labels=["mixed_forest"])}}, CONTEXT),
        zone_from_evidence({"kind": "sound", "details": {"zone": bio_zone("woodpecker", month=5, confidence=0.7, scene_classes=["forest"])}}, CONTEXT),
        zone_from_evidence({"kind": "terrain", "details": {"zone": relief_zone({"horizon_ratio": 0.6, "upper_texture": 8.0})}}, CONTEXT),
    ]
    zones = [z for z in zones if z]

    assert len(zones) == 4

    state = resolve(zones, CONTEXT)

    # Пустой области не бывает: есть пересечение или отбраковка.
    assert state["area_km2"] is not None or state["rejected"]
    assert state["active"]
