"""Раздел 6 (TZ 6.1–6.10): новые каналы, сетевые фильтры, конфликты.

Все каналы дают геометрию (band/point/polygon), а не проценты.
Сетевые вызовы (6.3/6.4/6.10) мокаются ``_overpass_*``.
Несовместные зоны дают zone_conflict через resolver.
"""

from __future__ import annotations

import pytest

from app.core.engine.conclusions.evidence.contract import enrich_evidence
from app.core.zone.resolver import build_zones, resolve
from app.core.zone.schema import zone_from_evidence


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
    "region_explicit": True,
    "created_at": "2026-07-15",
}


# ─────────────────────── 6.1 Лесозаготовка ───────────────────────


def test_logging_zone_is_band_with_season():
    from app.services.visualAnalysisService.weakClues.logging import logging_zones

    zones = logging_zones(
        ["stacked logging piles of lumber"],
        "2026-06-15",
    )

    assert len(zones) == 1
    assert zones[0]["kind"] == "band"
    assert zones[0]["geometry"]["lat_min"] >= 52.0
    assert zones[0]["time_window"]
    assert zones[0]["source_table"] == "logging_zones:logging_ops"


def test_logging_offseason_lowers_confidence():
    from app.services.visualAnalysisService.weakClues.logging import logging_zones

    summer = logging_zones(
        ["stacked logging piles of lumber"],
        "2026-06-15",
    )[0]
    winter = logging_zones(
        ["stacked logging piles of lumber"],
        "2026-01-15",
    )[0]

    assert summer["time_window"] is not None
    assert winter["time_window"] is None
    assert summer["confidence"] > winter["confidence"]


def test_logging_empty_labels():
    from app.services.visualAnalysisService.weakClues.logging import logging_zones

    assert logging_zones([]) == []


# ─────────────────────── 6.2 Грунт обочины ───────────────────────


def test_soil_zone_from_label():
    from app.services.visualAnalysisService.weakClues.soil import soil_zones

    zones = soil_zones(["red sandy soil in road cutting"])

    assert len(zones) == 1
    assert zones[0]["kind"] == "band"
    assert zones[0]["source_table"] == "soil_zones:red_sandy"
    assert zones[0]["confidence"] == 0.55


def test_soil_sand_metric_boosts_confidence():
    from app.services.visualAnalysisService.weakClues.soil import soil_zones

    zones = soil_zones(
        ["red sandy soil in road cutting"],
        metrics={"sand": 10.0},
    )

    assert zones[0]["confidence"] > 0.55


# ─────────────────────── 6.3 Класс дороги ───────────────────────


def test_features_from_signals_reads_labels_and_noise():
    from app.services.geoInspectorService import roads

    features = roads.features_from_signals(
        ["guardrail", "asphalt road or dirt road", "трасса"],
        noise_class="трасса",
        metrics={"sand": 0.1},
    )

    assert features["asphalt"] is True
    assert features["guardrail"] is True
    assert features["noise_class"] == "трасса"

    inferred = roads.infer_road_class(features)

    assert inferred["class"] == "federal"
    assert "motorway" in inferred["highway"]
    assert "highway" in inferred["highway"] or "primary" in inferred["highway"]


def test_features_sand_metric_sets_sand_shoulder():
    from app.services.geoInspectorService import roads

    features = roads.features_from_signals(metrics={"sand": 0.2})

    assert features["shoulder"] == "sand"


def test_matches_km_post_federal():
    from app.services.geoInspectorService import roads

    inferred = {"class": "federal"}

    assert roads.matches_km_post(inferred, "Р-132") is True
    assert roads.matches_km_post({"class": "regional"}, "Р-9") is False


def test_road_class_zone_point_nearest():
    from app.services.geoInspectorService import roads

    zone = roads.road_class_zone(
        (56.5, 34.7),
        {"class": "federal", "highway": ["primary"], "confidence": 0.6},
        nearby=[
            {"highway": "residential", "lat": 56.5, "lon": 34.7},
            {"highway": "primary", "lat": 56.52, "lon": 34.72},
        ],
    )

    assert zone["kind"] == "point"
    assert zone["geometry"]["lat"] == 56.52
    assert "primary" in zone["source_table"]


def test_filter_candidates_by_class_demotes_miss(monkeypatch):
    from app.services.geoInspectorService import roads

    def fake_highways(lat, lon, radius_m):
        if abs(lat - 58.1) > 0.1:
            return [{"highway": "residential"}]
        return [{"highway": "primary"}]

    monkeypatch.setattr(roads, "_overpass_highways", fake_highways)

    candidates = [
        {"lat": 56.5, "lon": 34.7, "confidence": 0.6},
        {"lat": 58.1, "lon": 37.9, "confidence": 0.6},
    ]

    demoted = roads.filter_candidates_by_class(
        candidates,
        {"class": "federal", "highway": ["primary"]},
    )

    assert demoted == 1
    assert candidates[0]["road_class_miss"] is True
    assert candidates[0]["confidence"] < 0.6
    assert candidates[1]["road_class_confirmed"] is True


# ─────────────────────── 6.4 Мост ───────────────────────


def test_bridge_near_returns_point(monkeypatch):
    from app.services.geoInspectorService import hydro

    def fake_hydro(lat, lon, radius_m):
        return [
            {
                "properties": {
                    "osm_id": 123,
                    "bridge": "yes",
                    "name": "Мост",
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": [34.72, 56.52],
                },
            }
        ]

    monkeypatch.setattr(hydro, "_overpass_hydro", fake_hydro)

    result = hydro.bridge_near(56.5, 34.7)

    assert result is not None
    assert len(result["bridges"]) == 1

    point = result["bridges"][0]

    assert point["kind"] == "point"
    assert point["geometry"]["lat"] == 56.52
    assert point["source_table"] == "overpass:bridge"


def test_bridge_near_none_when_no_bridge(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(
        hydro,
        "_overpass_hydro",
        lambda lat, lon, radius_m: [],
    )

    assert hydro.bridge_near(56.5, 34.7) is None


# ─────────────────────── 6.5 Сельхозархитектура ───────────────────────


def test_farm_rural_marker():
    from app.services.visualAnalysisService.weakClues.farm import farm_zones

    zones = farm_zones(["dark barn or farm building by road"])

    assert len(zones) == 1
    assert zones[0]["kind"] == "band"
    assert zones[0]["implies"]["settlement"] == "rural"


def test_farm_urban_marker():
    from app.services.visualAnalysisService.weakClues.farm import farm_zones

    zones = farm_zones(["multi-storey apartment blocks"])

    assert zones[0]["implies"]["settlement"] == "urban"


# ─────────────────────── 6.6–6.7 Усадьбы ───────────────────────


def test_estate_single_match_is_point():
    from app.services.visualAnalysisService.weakClues.estates import estate_zone

    zone = estate_zone(
        ["classical mansion with pediment"],
        center=(56.25, 34.45),
        radius_km=10.0,
        created_at="2026-07-15",
    )

    assert zone["kind"] == "point"
    assert zone["source_table"] == "estates:tornovo"


def test_estate_park_boosts_confidence():
    from app.services.visualAnalysisService.weakClues.estates import estate_zone

    plain = estate_zone(
        ["classical mansion with pediment"],
        center=(56.25, 34.45),
        radius_km=10.0,
    )
    with_park = estate_zone(
        ["classical mansion with pediment"],
        park_labels=["old linden trees near building"],
        center=(56.25, 34.45),
        radius_km=10.0,
    )

    assert with_park["confidence"] > plain["confidence"]


def test_estate_multiple_matches_is_polygon():
    from app.services.visualAnalysisService.weakClues.estates import estate_zone

    zone = estate_zone(["abandoned manor house with trees in roof"])

    assert zone["kind"] == "polygon"
    assert zone["implies"]["candidates_count"] > 1


def test_estate_anaera_penalties_confidence():
    from app.services.visualAnalysisService.weakClues.estates import estate_zone

    plain = estate_zone(
        ["classical mansion with pediment"],
        center=(56.25, 34.45),
        radius_km=10.0,
    )
    anaera = estate_zone(
        ["classical mansion with pediment"],
        center=(56.25, 34.45),
        radius_km=10.0,
        created_at="1700-01-01",
    )

    assert anaera["confidence"] < plain["confidence"]


# ─────────────────────── 6.8 Фено-точность кадра ───────────────────────


def test_frame_marker_from_metrics():
    from app.services.visualAnalysisService.weakClues.pheno_frame import frame_marker

    found = frame_marker(["broadleaf"], {"broadleaf": 60.0})

    assert found is not None
    assert found[0] == "full_leaf"


def test_pheno_frame_window_across_new_year():
    from app.services.visualAnalysisService.weakClues.pheno_frame import pheno_frame_zones

    zones = pheno_frame_zones(
        [{"metrics": {"snow": 20.0, "broadleaf": 0.0}}],
        "2026-01-15",
    )

    assert len(zones) == 1
    start, end = zones[0]["time_window"]

    assert start.startswith("2025-11")
    assert end.startswith("2026-03")


def test_pheno_frame_scene_vs_scene_conflict():
    """Летняя и зимняя сцены одного ролика → zone_conflict через resolver."""
    from app.services.visualAnalysisService.weakClues.pheno_frame import pheno_frame_zones

    zones = pheno_frame_zones(
        [
            {"metrics": {"broadleaf": 60.0}},
            {"metrics": {"snow": 20.0, "broadleaf": 0.0}},
        ],
        "2026-07-15",
    )

    assert len(zones) == 2

    evidence = [
        zone_from_evidence(
            {
                "kind": "pheno_frame",
                "confidence": zone["confidence"],
                "details": {"zone": zone},
            },
            context=CONTEXT,
        )
        for zone in zones
    ]
    evidence = [item for item in evidence if item]

    state = resolve(evidence, CONTEXT)

    assert any(
        item.get("kind") == "zone_conflict"
        for item in state.get("rejected") or []
    )


# ─────────────────────── 6.9 Тип леса ───────────────────────


def test_forest_zone_from_label():
    from app.services.visualAnalysisService.weakClues.forest import forest_type_zones

    zones = forest_type_zones(["pine forest edge"])

    assert len(zones) == 1
    assert zones[0]["source_table"] == "forest_types:pine_sandy"
    assert zones[0]["confidence"] == 0.45


def test_forest_metric_match_weaker_than_label():
    from app.services.visualAnalysisService.weakClues.forest import forest_type_zones

    by_metrics = forest_type_zones(
        metrics={"conifer": 12.0, "sand": 10.0},
    )

    assert len(by_metrics) == 1
    assert by_metrics[0]["source_table"] == "forest_types:pine_sandy"
    assert by_metrics[0]["confidence"] < 0.45


# ─────────────────────── 6.10 Солнечная ориентация ───────────────────────


def test_bearing_east():
    from app.services.geoInspectorService.solar_filter import bearing

    az = bearing(56.5, 34.7, 56.5, 34.8)

    assert abs(az - 90.0) < 2.0


def test_road_azimuth_from_injected_nodes():
    from app.services.geoInspectorService.solar_filter import road_azimuth_at

    az = road_azimuth_at(
        56.5,
        34.7,
        fetch=lambda lat, lon, radius_m: [(56.5, 34.7), (56.5, 34.8)],
    )

    assert az is not None
    assert abs(az - 90.0) < 2.0


def test_apply_solar_filter_penalises_mismatch():
    from app.services.geoInspectorService.solar_filter import apply_solar_filter

    candidates = [{"lat": 56.5, "lon": 34.7, "confidence": 0.5}]

    summary = apply_solar_filter(
        candidates,
        {"shadow_azimuth_deg": 270.0},
        fetch=lambda lat, lon, radius_m: [(56.5, 34.7), (56.5, 34.8)],
    )

    assert summary["penalised"] == 1
    assert candidates[0]["solar_mismatch"] is True
    assert candidates[0]["confidence"] < 0.5


def test_apply_solar_filter_consistent_no_penalty():
    from app.services.geoInspectorService.solar_filter import apply_solar_filter

    candidates = [{"lat": 56.5, "lon": 34.7, "confidence": 0.5}]

    summary = apply_solar_filter(
        candidates,
        {"shadow_azimuth_deg": 90.0},
        fetch=lambda lat, lon, radius_m: [(56.5, 34.7), (56.5, 34.8)],
    )

    assert summary["penalised"] == 0
    assert not candidates[0].get("solar_mismatch")


# ─────────────────────── Сборка и резолв раздела 6 ───────────────────────


def _section6_stages() -> dict:
    return {
        "visual_analysis": {
            "result": {
                "unique_geo_clues": [
                    {
                        "label": "stacked logging piles of lumber",
                        "type": "logging",
                        "max_confidence": 0.7,
                    },
                    {
                        "label": "red sandy soil in road cutting",
                        "type": "soil",
                    },
                    {
                        "label": "dark barn or farm building by road",
                        "type": "farm",
                        "max_confidence": 0.6,
                    },
                    {
                        "label": "classical mansion with pediment",
                        "type": "estate",
                    },
                    {
                        "label": "pine forest edge",
                        "type": "forest",
                    },
                ],
                "frames": [
                    {"metrics": {"broadleaf": 60.0, "conifer": 12.0}},
                ],
            }
        },
        "audio_structure": {"result": {}},
        "metadata": {"result": {"created_at": "2026-07-15"}},
        "map_localization": {
            "result": {"coordinates": {"lat": 56.25, "lon": 34.45}}
        },
    }


def test_collect_weak_clues_emits_section6_kinds():
    from app.services.visualAnalysisService.weakClues.service import collect_weak_clues

    clues = collect_weak_clues(_section6_stages(), duration=30.0)
    kinds = {clue["kind"] for clue in clues}

    expected = {"logging", "soil", "farm", "estate", "forest", "pheno_frame"}

    for kind in expected:
        assert kind in kinds, f"нет канала {kind}"


def test_section6_zones_resolve_without_error():
    from app.services.visualAnalysisService.weakClues.service import collect_weak_clues

    clues = collect_weak_clues(_section6_stages(), duration=30.0)
    evidence = enrich_evidence(
        clues,
        duration=30.0,
        profile={
            "created_at": "2026-07-15",
            "region": [54.0, 58.0, 30.0, 40.0],
        },
    )

    state = resolve(build_zones(evidence, CONTEXT), CONTEXT)

    assert "active" in state
    assert "rejected" in state

    types = {item["type"] for item in evidence if item.get("type")}

    assert "logging" in types
    assert "estate" in types


def test_section6_signals_extracted_from_evidence():
    from app.services.mapLocalizationService.inputs import _section6_signals

    evidence = [
        {"kind": "road_noise", "details": {"road_class": "трасса"}},
        {"kind": "sun", "details": {"shadow_azimuth_deg": 210.0}},
    ]
    visual = {
        "unique_geo_clues": [
            {"label": "guardrail", "type": "infrastructure"},
        ],
        "frames": [],
    }

    signals = _section6_signals(evidence, visual)

    assert signals["road_class_inferred"]["class"] == "federal"
    assert signals["shadow_azimuth_deg"] == 210.0
    assert signals["bridge_visible"] is False


def test_localize_applies_section6_filters(monkeypatch):
    """use_network=True + сигналы раздела 6 → кандидаты понижаются фильтрами."""
    from app.services.mapLocalizationService import engine
    from app.services.geoInspectorService import hydro, roads, solar_filter

    monkeypatch.setattr(
        roads,
        "_overpass_highways",
        lambda lat, lon, radius_m: [],
    )
    monkeypatch.setattr(
        hydro,
        "_overpass_hydro",
        lambda lat, lon, radius_m: [],
    )
    monkeypatch.setattr(
        solar_filter,
        "_overpass_road_nodes",
        lambda lat, lon, radius_m: [(lat, lon), (lat + 0.01, lon)],
    )

    values = {
        "gps_points": [
            {"lat": 56.5, "lon": 34.7, "radius_km": 2.0, "confidence": 0.9},
        ],
        "use_network": True,
        "road_class_inferred": {
            "class": "federal",
            "highway": ["motorway", "trunk", "primary"],
        },
        "bridge_visible": True,
        "shadow_azimuth_deg": 270.0,
    }

    result = engine.localize(values)
    candidates = result.get("candidates") or []

    assert candidates, "движок должен вернуть кандидата"

    top = candidates[0]

    assert top.get("road_class_miss") is True
    assert top.get("bridge_miss") is True
    assert top.get("solar_mismatch") is True


def test_localize_skips_filters_without_network(monkeypatch):
    """use_network=False → сетевые фильтры раздела 6 не вызываются."""
    from app.services.mapLocalizationService import engine
    from app.services.geoInspectorService import roads

    def boom(lat, lon, radius_m):
        raise AssertionError("сеть не должна вызываться при use_network=False")

    monkeypatch.setattr(roads, "_overpass_highways", boom)

    values = {
        "gps_points": [
            {"lat": 56.5, "lon": 34.7, "radius_km": 2.0, "confidence": 0.9},
        ],
        "use_network": False,
        "road_class_inferred": {
            "class": "federal",
            "highway": ["motorway", "trunk", "primary"],
        },
        "bridge_visible": True,
        "shadow_azimuth_deg": 270.0,
    }

    result = engine.localize(values)
    candidates = result.get("candidates") or []

    assert candidates
    assert not candidates[0].get("road_class_miss")
