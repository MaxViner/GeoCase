"""Усадьба, покров и фенология кадра (ТЗ 4.mp4, B8+).

Проверяются чистые правила без моделей: покров — не вода,
макро-кадры не задают сезон, весенняя марка не спорит с летом,
зоны не «суждают» область за пределы априора, усадьба вытесняет
«исчезнувшую деревню», а Конспект получает блок ориентиров.
"""

from __future__ import annotations

from app.core.engine import archetypes as archetypes_layer
from app.core.engine import engine
from app.core.zone.resolver import resolve
from app.core.zone.schema import normalize_zone
from app.services.geoInspectorService.location import _landmark_evidence
from app.services.summarizationService.summary import _analytical_report
from app.services.visualAnalysisService.weakClues import service as weak
from app.services.visualAnalysisService.weakClues.pheno_frame import (
    pheno_frame_zones,
)


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
    "region_explicit": True,
    "time_window": ["2026-06-15", "2026-08-20"],
    "year": 2026,
    "duration": 35.0,
    "countries": [],
}


def _landmarks():
    return [
        {
            "kind": "manor",
            "label_ru": "Двухэтажная каменная усадьба",
            "source": "visual",
            "visual_confirmed": True,
            "floors": 2,
            "material": "камень/кирпич",
            "features": ["колонна", "балкон"],
            "timestamps": [1.2, 4.0],
            "bbox": [0.0, 0.0, 1.0, 0.84],
            "best_artifact": None,
            "quote": None,
        },
        {
            "kind": "church",
            "label_ru": "Церковь",
            "source": "speech",
            "visual_confirmed": False,
            "timestamps": [2.0],
            "quote": "вон церковь, метров двести",
            "note": "~200 м — версия",
        },
        {
            "kind": "foundation",
            "label_ru": "Фундамент и остатки кладки",
            "source": "visual",
            "visual_confirmed": True,
            "timestamps": [5.0],
            "bbox": [0.1, 0.6, 0.5, 0.9],
        },
        {
            "kind": "path",
            "label_ru": "Прямая тропинка",
            "source": "visual",
            "visual_confirmed": True,
            "timestamps": [1.333, 2.0],
            "bbox": [0.2, 0.4, 0.8, 0.6],
        },
        {
            "kind": "season",
            "label_ru": "Сезон по речи: жара 25 °C",
            "source": "speech",
            "visual_confirmed": False,
            "timestamps": [3.0],
            "quote": "жара 25 градусов",
        },
    ]


def test_landcover_clue_is_not_water():
    """Покров больше не выдаёт себя за воду и не создаёт водную зону."""

    clues = weak._landcover_clues(
        {"landscape": ["mixed forest"], "frames": []},
        10.0,
    )

    assert clues
    assert clues[0]["kind"] == "landcover"
    assert all(item["kind"] != "water" for item in clues)


def test_macro_frame_does_not_set_season():
    """Макро-кадр (снег/стена крупным планом) не задаёт сезон сцены."""

    zones = pheno_frame_zones([
        {
            "scene": {"kind": "macro"},
            "metrics": {"broadleaf": 60.0},
        },
    ])

    assert zones == []


def test_spring_frame_marker_filtered_by_summer_scene():
    """Распускающаяся берёза не спорит с уже определённым летом."""

    visual = {
        "frames": [
            {
                "scene": {"kind": "scene"},
                "metrics": {"broadleaf": 30.0, "birch_bark": 5.0},
            },
        ],
        "phenology": {
            "clue": {
                "details": {
                    "date_window": ["2026-06-15", "2026-08-20"],
                },
            },
        },
    }

    assert weak._pheno_frame_clues(visual, None, 10.0) == []

    # Без опорного окна та же марка остаётся: фильтр не режет всё.
    assert weak._pheno_frame_clues(
        {"frames": visual["frames"]},
        None,
        10.0,
    )


def test_zones_do_not_narrow_beyond_prior():
    """Полоса шире априора не делает область «уже», чем априор."""

    zone = normalize_zone({
        "kind": "band",
        "geometry": {
            "lat_min": 53.0,
            "lat_max": 59.0,
            "lon_min": 29.0,
            "lon_max": 41.0,
        },
        "confidence": 0.6,
        "source_table": "test:wide",
    })

    state = resolve([zone], CONTEXT)

    assert state["area_km2"] is not None
    assert state["prior_area_km2"] is not None
    assert state["narrowed"] is False


def test_estate_rule_displaces_village_site():
    """Усадьба — более конкретный класс места; R11 не сеется рядом."""

    evidence = [
        {
            "type": "estate",
            "kind": "estate",
            "text": "Усадьба: двухэтажная каменная усадьба",
            "confidence": 0.85,
            "implies": {
                "region": [55.0, 56.0],
                "time": ["2026-06-15", "2026-08-20"],
            },
            "details": {
                "church": {"visual_confirmed": False},
                "path": {"label_ru": "тропинка"},
            },
        },
        {
            "type": "village_site",
            "text": "Исчезнувшая малодворная деревня",
            "confidence": 0.6,
            "implies": {"region": [55.0, 56.0]},
        },
    ]

    result = engine.evaluate(evidence, dict(CONTEXT))
    hypotheses = result.get("hypotheses") or []
    rule_ids = [item.get("rule_id") for item in hypotheses]

    assert rule_ids
    assert rule_ids[0] == "R13"
    assert "R11" not in rule_ids
    assert "усадьб" in hypotheses[0]["statement"].casefold()
    assert all(
        "исчезнувшая деревня" not in str(
            item.get("statement") or ""
        ).casefold()
        for item in hypotheses
    )


def test_archetypes_skip_village_when_estate():
    """Деревенские архетипы не предлагаются рядом с усадьбой."""

    built = archetypes_layer.build(
        dict(CONTEXT),
        [{"type": "estate"}],
    )
    ids = {item["archetype"]["id"] for item in built}

    assert "vanished_village_by_road" not in ids
    assert "village_at_crossroads" not in ids
    assert "abandoned_homestead" in ids


def test_landmark_evidence_builds_estate():
    """Ориентиры visual_analysis становятся локационной уликой estate."""

    evidence = _landmark_evidence(
        {"visual_analysis": {"result": {"landmarks": _landmarks()}}},
        35.0,
    )

    assert len(evidence) == 1
    item = evidence[0]

    assert item["kind"] == "estate"
    assert item["details"]["church"]["visual_confirmed"] is False
    assert item["details"]["visual_confirmed"] is True
    assert "версия по речи" in item["text"]
    assert item["start"] == 1.2
    assert item["end"] == 4.0


def test_report_has_estate_scenario_and_landmarks():
    """Конспект: усадебный вердикт, проверки и блок ориентиров."""

    stages = {
        "visual_analysis": {
            "result": {
                "landmarks": _landmarks(),
                "frames": [],
            },
        },
        "location_evidence": {
            "result": {
                "dossier": {
                    "hypotheses": [{
                        "bbox": {
                            "lat_min": 56.0,
                            "lat_max": 58.6,
                            "lon_min": 31.0,
                            "lon_max": 37.5,
                        },
                    }],
                    "profile": {"region": "Тверская область"},
                },
            },
        },
    }

    report = _analytical_report(stages, [], [], [])

    # search_area читается из dossier, а не с верхнего уровня стадии.
    assert report["search_area"]["latitude"] == [56.0, 58.6]
    assert report["search_area"]["region"] == "Тверская область"

    assert "усадьб" in report["verdict"].casefold()
    assert any(
        "усадьб" in line.casefold()
        for line in report["verification"]
    )
    assert any(
        "усадьб" in line.casefold()
        for line in report["visible_clues"]
    )
    assert any(
        "церковь" in line.casefold()
        for line in report["visible_clues"]
    )

    kinds = {item["kind"] for item in report["landmarks"]}
    assert {"manor", "church", "foundation", "path", "season"} <= kinds

    church = next(
        item for item in report["landmarks"]
        if item["kind"] == "church"
    )
    assert church["visual_confirmed"] is False
