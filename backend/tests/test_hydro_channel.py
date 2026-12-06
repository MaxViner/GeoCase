"""4.4 Река как геометрия места: ширина, тропинка, слои карты.

Проверяем три уровня:
- речевой канал ширины (claim ``river_width``);
- визуальная улика ``hydro`` (река + диапазон + параллельная тропа);
- OSM-поиск рек нужной ширины и слои карты.
"""

from __future__ import annotations

from app.services.audioService import speech_claims
from app.services.visualAnalysisService.weakClues import hydro as weak_hydro
from app.services.visualAnalysisService.weakClues import service as weak_service


def _water_clue(**width):
    evidence_width = {
        "type": "водоём",
        "width_class": "не определено",
        "estimate_m": None,
        "scene_hint": "средняя",
        **width,
    }

    return {
        "kind": "water",
        "label": "river or stream",
        "type": "water",
        "max_confidence": 0.71,
        "frame_count": 3,
        "timestamps": [6.0],
        "best_timestamp": 6.0,
        "best_frame": "frames/6.jpg",
        "best_evidence": {"water_mask": 6.4, "width": evidence_width},
    }


def _path_clue():
    return {
        "kind": "terrain_trace",
        "label": "path or track",
        "label_ru": "тропинка или тропа",
        "type": "terrain_trace",
        "max_confidence": 0.5,
        "frame_count": 1,
    }


# ─────────────────────── речь ───────────────────────


def test_width_m_parses_digits_and_words():
    assert speech_claims.width_m("ширина 30–40 метров") == (30.0, 40.0)
    assert speech_claims.width_m("шириной 35 м") == (35.0, 35.0)
    assert speech_claims.width_m("тридцать-сорок метров") == (30.0, 40.0)
    assert speech_claims.width_m("река без числа") is None


def test_extract_claims_adds_river_width_details():
    stages = {
        "speech": {
            "result": {
                "segments": [
                    {
                        "text": "река шириной тридцать-сорок метров",
                        "start": 1.0,
                        "end": 2.0,
                        "probability": 0.9,
                    }
                ]
            }
        }
    }

    claims = speech_claims.extract_claims(stages)
    kinds = {item["kind"] for item in claims}

    assert "river" in kinds
    assert "river_width" in kinds

    width_claim = next(
        item for item in claims if item["kind"] == "river_width"
    )

    assert width_claim["details"]["width_m"] == [30.0, 40.0]
    assert width_claim["details"]["width_source"] == "speech"


# ─────────────────────── визуальная улика ───────────────────────


def test_build_hydro_clue_intersects_visual_width_with_target():
    visual = {
        "unique_geo_clues": [
            _water_clue(width_hint_m=[20, 60], river_like=True),
            _path_clue(),
        ],
        "speech_claims": [],
    }

    clue = weak_hydro.build_hydro_clue(visual, duration=20.0)

    assert clue is not None
    assert clue["kind"] == "water"
    assert clue["details"]["origin"] == "hydro"
    assert clue["details"]["river_width_m"] == [30.0, 40.0]
    assert clue["details"]["width_source"] == "visual_geometry+river_target"
    assert clue["details"]["parallel_path"] is True
    assert "параллельная тропинка" in clue["details"]["geometry_text"].casefold()
    assert "не измерение" in clue["details"]["geometry_text"].casefold()


def test_build_hydro_clue_none_without_water():
    assert weak_hydro.build_hydro_clue({"unique_geo_clues": []}, 10.0) is None


def test_collect_weak_clues_has_single_water_channel():
    visual = {
        "unique_geo_clues": [
            _water_clue(width_hint_m=[20, 60], river_like=True),
            _path_clue(),
        ],
        "speech_claims": [],
        "frames": [],
    }
    stages = {"visual_analysis": {"result": visual}}

    clues = weak_service.collect_weak_clues(stages, duration=20.0)
    water = [item for item in clues if item.get("kind") == "water"]

    assert len(water) == 1
    assert water[0]["details"]["origin"] == "hydro"


# ─────────────────────── OSM-поиск ───────────────────────


def _river_network():
    return [
        {
            "osm_type": "way",
            "osm_id": 1,
            "tags": {"waterway": "river", "width": "35", "name": "Тверца"},
            "coords": [[35.0, 56.0], [35.1, 56.0]],
            "is_path": False,
            "geometry": {
                "type": "LineString",
                "coordinates": [[35.0, 56.0], [35.1, 56.0]],
            },
        },
        {
            "osm_type": "way",
            "osm_id": 2,
            "tags": {"waterway": "river", "width": "10", "name": "Ручей"},
            "coords": [[35.0, 56.2], [35.1, 56.2]],
            "is_path": False,
            "geometry": {
                "type": "LineString",
                "coordinates": [[35.0, 56.2], [35.1, 56.2]],
            },
        },
        {
            "osm_type": "way",
            "osm_id": 3,
            "tags": {"highway": "path"},
            "coords": [[35.0, 56.0005], [35.1, 56.0005]],
            "is_path": True,
            "geometry": {
                "type": "LineString",
                "coordinates": [[35.0, 56.0005], [35.1, 56.0005]],
            },
        },
    ]


def test_river_zones_match_width_and_parallel_path(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(
        hydro,
        "_overpass_river_network",
        lambda lat, lon, r: _river_network(),
    )

    zone_geometry = {
        "type": "Polygon",
        "coordinates": [[
            [34.95, 55.95],
            [35.15, 55.95],
            [35.15, 56.05],
            [34.95, 56.05],
            [34.95, 55.95],
        ]],
    }

    result = hydro.river_zones(
        56.0,
        35.0,
        target_width_m=(30.0, 40.0),
        zone_geometry=zone_geometry,
    )

    assert result is not None
    assert result["available"] is True
    assert len(result["zones"]) == 1
    assert result["zones"][0]["details"]["width_m"] == [35.0, 35.0]
    assert result["zones"][0]["details"]["match"] == "width"
    assert result["zones"][0]["details"]["parallel_path"] is True
    assert result["width_match_count"] == 1
    assert result["parallel_path"] is True

    layers = {item["properties"]["layer"] for item in result["features"]}

    assert {"river", "river_zone", "river_path", "river_intersection"} <= layers
    assert result["intersections"]


def test_river_zones_none_without_network(monkeypatch):
    from app.services.geoInspectorService import hydro

    monkeypatch.setattr(
        hydro,
        "_overpass_river_network",
        lambda lat, lon, r: [],
    )

    assert hydro.river_zones(56.0, 35.0) is None


# ─────────────────────── карта ───────────────────────


def test_localize_adds_river_layers(monkeypatch):
    from app.services.geoInspectorService import hydro
    from app.services.mapLocalizationService import engine

    zone_geometry = {
        "type": "Polygon",
        "coordinates": [[
            [34.9, 55.9],
            [35.1, 55.9],
            [35.1, 56.1],
            [34.9, 56.1],
            [34.9, 55.9],
        ]],
    }

    def fake_river_zones(lat, lon, **kwargs):
        return {
            "available": True,
            "target_width_m": [30.0, 40.0],
            "zones": [{
                "id": "river:1",
                "kind": "polygon",
                "geometry": zone_geometry,
                "confidence": 0.85,
                "source_table": "overpass:river",
                "implies": {"region": [55.9, 56.1, 34.9, 35.1]},
                "hard": False,
                "details": {
                    "width_m": [35.0, 35.0],
                    "width_source": "osm_tag",
                    "match": "width",
                    "parallel_path": True,
                },
            }],
            "rivers": [{
                "osm_id": 1,
                "name": "Тверца",
                "width_m": [35.0, 35.0],
                "width_source": "osm_tag",
                "match": "width",
                "parallel_path": True,
            }],
            "features": [{
                "type": "Feature",
                "geometry": zone_geometry,
                "properties": {
                    "layer": "river_zone",
                    "id": "river:1",
                    "name": "Тверца",
                },
            }],
            "intersections": [],
            "parallel_paths": [],
        }

    monkeypatch.setattr(hydro, "river_zones", fake_river_zones)

    values = {
        "use_network": True,
        "center": {"lat": 56.0, "lon": 35.0},
        "hydro_clue": {
            "kind": "water",
            "details": {
                "origin": "hydro",
                "river_width_m": [30.0, 40.0],
                "parallel_path": True,
            },
        },
    }

    result = engine.localize(values)

    assert result["hydro"]["available"] is True
    assert result["hydro"]["river_count"] == 1
    assert result["hydro"]["parallel_path"] is True

    layers = {
        item["properties"]["layer"]
        for item in result["geojson"]["features"]
        if item.get("properties")
    }

    assert "river_zone" in layers


def test_hypothesis_has_geometry_text():
    from app.core.engine.engine import run
    from app.core.engine.conclusions.conclusions import render_hypothesis

    evidence = [
        {
            "kind": "coordinates",
            "type": "coordinates",
            "observed": "GPS",
            "implies": {"lat": 56.0, "lon": 35.0, "region": [56.0, 56.1, 35.0, 35.1]},
            "weight": 0.9,
        },
        {
            "kind": "water",
            "type": "water",
            "observed": "Река",
            "weight": 0.6,
            "details": {
                "origin": "hydro",
                "geometry_text": (
                    "Река шириной ~30–40 м и параллельная тропинка"
                ),
            },
        },
    ]

    result = run(evidence)
    hypothesis = result["hypotheses"][0]

    assert hypothesis["geometry_text"].startswith("Река шириной")
    assert "Геометрия места" in render_hypothesis(hypothesis, 1)


def test_summary_water_clue_mentions_geometry():
    from app.services.summarizationService import summary

    visual = {
        "frames": [
            {
                "timestamp": 6.0,
                "geo_clues": [
                    {
                        "type": "water",
                        "label": "river or stream",
                        "label_ru": "река или ручей",
                        "description": "Видна вода.",
                        "confidence": 0.71,
                        "match_priority": "high",
                        "source": "segformer",
                        "evidence": {"water_mask": 6.4},
                    }
                ],
            }
        ],
        "unique_geo_clues": [
            _water_clue(width_hint_m=[20, 60], river_like=True),
            _path_clue(),
        ],
    }
    stages = {
        "prepare": {"result": {"duration": 20.0}},
        "visual_analysis": {"result": visual},
    }

    clues = summary._location_clues(stages)
    entry = next(item for item in clues if item["kind"] == "water")

    assert "Геометрия места" in entry["description"]
    assert "30–40" in entry["description"]
    assert "не измерение" in entry["description"].casefold()
    assert entry["evidence"]["width"]["river_width_m"] == [30.0, 40.0]
    assert entry["evidence"]["width"]["parallel_path"] is True
