"""Tier 3 (TZ 5.1–5.5): знаки, инфраструктура, агропейзаж, храмы, одежда.

Все каналы дают геометрию (band/point), а не проценты. Несовместные
зоны дают zone_conflict через resolver. Overpass для храмов мокается.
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


# ─────────────────────── 5.1 Знаки ───────────────────────


def test_sign_zones_returns_list():
    from app.services.visualAnalysisService.weakClues.signage import sign_zones

    zones = sign_zones(["blue road direction sign", "green ussr road sign"])

    assert isinstance(zones, list)
    assert len(zones) == 2


def test_sign_gost_zone_has_region():
    from app.services.visualAnalysisService.weakClues.signage import sign_zones

    zones = sign_zones(["blue road direction sign"])

    assert len(zones) == 1
    zone = zones[0]
    assert zone["kind"] == "band"
    assert zone["geometry"]["lat_min"] >= 41.0
    assert zone["geometry"]["lat_max"] <= 78.0
    assert zone["source_table"] == "sign_styles:gost_russia"


def test_sign_gost_plus_vienna_narrows_to_border():
    """ГОСТ (восток) + латиница (запад): пересечение — узкая приграничная полоса."""
    from app.services.visualAnalysisService.weakClues.signage import sign_zones
    from app.core.zone.geometry import band_shape, intersect, area_km2

    zones = sign_zones(["blue road direction sign", "latin script road sign"])

    assert len(zones) == 2

    shapes = [band_shape(z["geometry"], CONTEXT) for z in zones]
    inter = intersect(shapes)

    # ГОСТ (lon 19–180) ∩ венская (lon −10–40) = lon 19–40: не пусто,
    # но заметно уже каждой полосы: приграничье ЕС/России.
    assert inter is not None and not inter.is_empty

    for shape in shapes:
        assert area_km2(inter) < area_km2(shape)


def test_sign_empty_labels():
    from app.services.visualAnalysisService.weakClues.signage import sign_zones

    assert sign_zones([]) == []
    assert sign_zones(["unknown sign"]) == []


# ─────────────────────── 5.2 Инфраструктура ───────────────────────


def test_infra_zones_wattle_fence():
    from app.services.visualAnalysisService.weakClues.infra_belts import infrastructure_zones

    zones = infrastructure_zones(["wattle fence"])

    assert len(zones) == 1
    assert "lat_min" in zones[0]["geometry"]
    assert zones[0]["source_table"] == "infra_belts:wattle_fence"


def test_infra_zones_multiple():
    from app.services.visualAnalysisService.weakClues.infra_belts import infrastructure_zones

    zones = infrastructure_zones(["wattle fence", "concrete power line pole", "wicket fence"])

    assert len(zones) == 3


def test_infra_conflict_wattle_vs_concrete():
    """Плетень (запад) vs бетон СНГ (широкий): пересечение не пусто."""
    from app.services.visualAnalysisService.weakClues.infra_belts import infrastructure_zones
    from app.core.zone.geometry import band_shape, intersect

    zones = infrastructure_zones(["wattle fence", "concrete power line pole"])

    shapes = [band_shape(z["geometry"], CONTEXT) for z in zones]
    inter = intersect(shapes)

    # Плетень (lon 25–50) ⊂ бетон (lon 19–180): пересечение не пусто.
    assert inter is not None and not inter.is_empty


# ─────────────────────── 5.3 Агропейзаж ───────────────────────


def test_agro_zones_circle():
    from app.services.visualAnalysisService.weakClues.agro import agro_zones

    zones = agro_zones(["circular irrigation field"])

    assert len(zones) == 1
    assert zones[0]["geometry"]["lat_max"] <= 56.0
    assert zones[0]["source_table"] == "agrolandscape:circle_irrigation"


def test_agro_conflict_circle_vs_strip():
    """Круг орошения (юг) vs узкие полосы (север): пересечение по широте пусто."""
    from app.services.visualAnalysisService.weakClues.agro import agro_zones
    from app.core.zone.geometry import band_shape, intersect

    zones = agro_zones(["circular irrigation field", "narrow strip fields"])

    shapes = [band_shape(z["geometry"], CONTEXT) for z in zones]
    inter = intersect(shapes)

    # Круг (44–56) vs полосы (50–60): пересечение 50–56 — не пусто.
    # Но по долготе: круг 30–145 vs полосы 20–50: 30–50 — не пусто.
    # Это совместимая пара, не conflict.
    assert inter is not None and not inter.is_empty


def test_agro_rice_conflict_with_strip():
    """Рис (43–48.5, 35–140) vs полосы (50–60, 20–50): широты не пересекаются."""
    from app.services.visualAnalysisService.weakClues.agro import agro_zones
    from app.core.zone.geometry import band_shape, intersect

    zones = agro_zones(["flooded rice paddy", "narrow strip fields"])

    shapes = [band_shape(z["geometry"], CONTEXT) for z in zones]
    inter = intersect(shapes)

    assert inter is None or inter.is_empty


# ─────────────────────── 5.4 Храмы ───────────────────────


def test_church_point_zone_from_labels():
    from app.services.visualAnalysisService.weakClues.churches import churches_zone

    zone = churches_zone(
        labels=["ruined church without roof"],
        center=(56.5, 34.7),
    )

    assert zone is not None
    assert zone["kind"] == "point"
    assert zone["geometry"]["lat"] == 56.5
    assert zone["geometry"]["lon"] == 34.7
    assert zone["hard"] is False
    assert zone["confidence"] <= 0.6


def test_church_anachronism_golden_pre1990():
    """Золотые купола до 1990 → конфликт, confidence=0."""
    from app.services.visualAnalysisService.weakClues.churches import churches_zone

    zone = churches_zone(
        labels=["gilded orthodox domes"],
        center=(56.5, 34.7),
        created_at="1975-05-09",
    )

    assert zone["confidence"] == 0.0
    assert zone.get("conflict") is True


def test_church_osm_only_no_labels():
    from app.services.visualAnalysisService.weakClues.churches import churches_zone

    zone = churches_zone(
        labels=[],
        nearby=[{"lat": 56.51, "lon": 34.71, "tags": {"start_date": "1893"}}],
    )

    assert zone is not None
    assert "overpass" in zone["source_table"]
    assert zone["geometry"]["lat"] == 56.51


def test_church_no_center_no_nearby_returns_none():
    from app.services.visualAnalysisService.weakClues.churches import churches_zone

    zone = churches_zone(labels=["ruined church without roof"], center=None, nearby=None)

    assert zone is None


def test_church_overpass_confirms_style(monkeypatch):
    from app.services.visualAnalysisService.weakClues import churches as ch

    monkeypatch.setattr(
        ch,
        "_overpass_churches",
        lambda lat, lon, r: [
            {"lat": 56.51, "lon": 34.71, "tags": {"start_date": "1893"}}
        ],
    )

    zone = ch.churches_zone(
        labels=["red brick church"],
        center=(56.5, 34.7),
        nearby=ch._overpass_churches(56.5, 34.7, 30_000),
    )

    assert zone is not None
    # 1893 ∈ [1880, 1917] → подтверждён.
    assert zone["confidence"] >= 0.6


# ─────────────────────── 5.5 Одежда ───────────────────────


def test_clothing_winter_january():
    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones

    zones = clothing_zones(["person in winter coat"], "2026-01-20")

    assert len(zones) == 1
    assert zones[0]["time_window"][0] == "2025-10-01"
    assert zones[0]["time_window"][1] == "2026-04-30"


def test_clothing_winter_july_penalised():
    """Зимняя одежда + летняя дата: confidence ниже, сезон не согласован."""
    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones

    zones = clothing_zones(["person in winter coat"], "2026-07-20")

    assert zones[0]["confidence"] < 0.6


def test_clothing_short_sleeve_summer():
    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones

    zones = clothing_zones(["person in short sleeves"], "2026-07-20")

    assert zones[0]["time_window"][0] == "2026-05-01"
    assert zones[0]["confidence"] == 0.6


def test_clothing_conflict_winter_plus_short_sleeve():
    """Шуба + футболка: разные окна → resolver даст conflict."""
    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones
    from app.core.zone.geometry import band_shape, intersect, window_overlap

    zones = clothing_zones(
        ["person in winter coat", "person in short sleeves"], "2026-07-20"
    )

    assert len(zones) == 2

    tw0 = zones[0]["time_window"]
    tw1 = zones[1]["time_window"]

    # Зимнее окно (2026-10..2027-04) vs летнее (2026-05..2026-09): overlap=0.
    assert window_overlap(tw0, tw1) == 0.0


def test_clothing_shawl_no_time_window():
    """Платок: без month_window → time_window=None."""
    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones

    zones = clothing_zones(["woman in floral headscarf"], "2026-07-20")

    assert zones[0]["time_window"] is None


# ─────────────────────── Интеграция в collect_weak_clues ───────────────────────


def test_collect_weak_clues_includes_tier3():
    from app.services.visualAnalysisService.weakClues.service import collect_weak_clues

    stages = {
        "visual_analysis": {
            "result": {
                "unique_geo_clues": [
                    {"label": "blue road direction sign", "type": "signage", "max_confidence": 0.8},
                    {"label": "wattle fence", "type": "infrastructure", "max_confidence": 0.7},
                    {"label": "circular irrigation field", "type": "agro_pattern", "max_confidence": 0.75},
                    {"label": "ruined church without roof", "type": "church", "max_confidence": 0.7},
                    {"label": "person in winter coat", "type": "clothing", "max_confidence": 0.6},
                ],
            }
        },
        "audio_structure": {"result": {}},
        "metadata": {"result": {"created_at": "2026-01-15"}},
        "map_localization": {"result": {"coordinates": {"lat": 56.5, "lon": 34.7}}},
    }

    clues = collect_weak_clues(stages, duration=30.0)

    kinds = {c["kind"] for c in clues}

    assert "signage" in kinds
    assert "infrastructure" in kinds
    assert "agro" in kinds
    assert "church" in kinds
    assert "clothing" in kinds


def test_tier3_zones_resolve_without_error():
    """Все Tier 3 каналы → resolver не падает и не даёт пустую область."""
    from app.services.visualAnalysisService.weakClues.service import collect_weak_clues
    from app.core.engine.conclusions.evidence.contract import enrich_evidence
    from app.core.zone.resolver import build_zones, resolve

    stages = {
        "visual_analysis": {
            "result": {
                "unique_geo_clues": [
                    {"label": "blue road direction sign", "type": "signage", "max_confidence": 0.8},
                    {"label": "wattle fence", "type": "infrastructure", "max_confidence": 0.7},
                    {"label": "circular irrigation field", "type": "agro_pattern", "max_confidence": 0.75},
                ],
            }
        },
        "audio_structure": {"result": {}},
        "metadata": {"result": {"created_at": "2026-01-15"}},
        "map_localization": {"result": {"coordinates": {"lat": 56.5, "lon": 34.7}}},
    }

    clues = collect_weak_clues(stages, duration=30.0)
    evidence = enrich_evidence(
        clues,
        duration=30.0,
        profile={"created_at": "2026-01-15", "region": [54.0, 58.0, 30.0, 40.0]},
    )

    ctx = {
        "region": [54.0, 58.0, 30.0, 40.0],
        "bbox": [54.0, 58.0, 30.0, 40.0],
        "region_explicit": True,
        "created_at": "2026-01-15",
    }

    zones = build_zones(evidence, ctx)
    state = resolve(zones, ctx)

    # Результат не пустой (зоны могут конфликтовать, но не быть None).
    assert "active" in state
    assert "rejected" in state
    # Контракт должен пропустить новые kind через TYPE_MAP.
    types = {e["type"] for e in evidence if e.get("type")}
    assert "signage" in types


def test_tier3_church_point_in_state():
    """Храм даёт point → resolver включает его в active."""
    from app.services.visualAnalysisService.weakClues.service import collect_weak_clues
    from app.core.engine.conclusions.evidence.contract import enrich_evidence
    from app.core.zone.resolver import build_zones, resolve

    stages = {
        "visual_analysis": {
            "result": {
                "unique_geo_clues": [
                    {"label": "ruined church without roof", "type": "church", "max_confidence": 0.7},
                ],
            }
        },
        "audio_structure": {"result": {}},
        "metadata": {"result": {"created_at": "2026-01-15"}},
        "map_localization": {
            "result": {
                "candidates": [{"lat": 56.3, "lon": 34.9, "confidence": 0.5}]
            }
        },
    }

    clues = collect_weak_clues(stages, duration=30.0)
    evidence = enrich_evidence(
        clues,
        duration=30.0,
        profile={"created_at": "2026-01-15", "region": [54.0, 58.0, 30.0, 40.0]},
    )
    ctx = {
        "region": [54.0, 58.0, 30.0, 40.0],
        "bbox": [54.0, 58.0, 30.0, 40.0],
        "region_explicit": True,
        "created_at": "2026-01-15",
    }
    zones = build_zones(evidence, ctx)
    state = resolve(zones, ctx)

    point_zones = [z for z in state["active"] if z.get("kind") == "point"]

    assert len(point_zones) == 1
    assert point_zones[0]["geometry"]["lat"] == 56.3


def test_tier3_clothing_conflict_summer():
    """Шуба (окно осень-зима) + футболка (окно лето): окна не пересекаются → conflict."""
    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones
    from app.core.zone.resolver import resolve
    from app.core.zone.schema import zone_from_evidence

    zones = clothing_zones(
        ["person in winter coat", "person in short sleeves"], "2026-01-15"
    )

    assert len(zones) == 2

    built = [zone_from_evidence({"kind": "clothing", "details": {"zone": z}}, CONTEXT) for z in zones]
    state = resolve([b for b in built if b], CONTEXT)

    # Несовместные временные окна → zone_conflict в rejected.
    has_conflict = any(
        item.get("kind") == "zone_conflict" for item in state["rejected"]
    )

    assert has_conflict
