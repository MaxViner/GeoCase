"""Тесты канала визуальных гео-улик (TZ_VISUAL_FIX, P0/P1).

Проверяются чистые функции: классификация макро/сцена, пиксельная
валидация, каноническая дедупликация, атрибут ширины воды и
golden-метрика. Тяжёлые модели (SegFormer, детектор) здесь не
запускаются — тесты быстрые и не требуют GPU.
"""

from __future__ import annotations

from app.services.visualAnalysisService.golden import evaluate_golden
from app.services.visualAnalysisService.location_clues import (
    synthesize_frame,
)
from app.services.visualAnalysisService.scene import classify_frame
from app.services.visualAnalysisService.validation import (
    canonical_entity,
    validate_clue,
)


def _scene_frame(**metrics) -> dict:
    base = {
        "sky": 8.0,
        "vegetation": 30.0,
        "water": 0.0,
        "smooth_lower": 10.0,
        "edge_density": 25.0,
        "horizon_ratio": 0.5,
    }
    base.update(metrics)

    return {
        "objects": [{"label": "tree", "area_percent": 30.0}],
        "metrics": base,
    }


def _macro_frame() -> dict:
    return {
        "objects": [{"label": "wall", "area_percent": 95.0}],
        "metrics": {
            "sky": 0.0,
            "vegetation": 0.0,
            "water": 0.0,
            "smooth_lower": 92.0,
            "edge_density": 2.0,
            "horizon_ratio": 0.0,
        },
    }


def test_scene_with_vegetation_is_scene():
    result = classify_frame(_scene_frame())

    assert result["kind"] == "scene"
    assert result["scene_area"] >= 1.5


def test_wall_on_smooth_macro_frame_is_macro():
    result = classify_frame(_macro_frame())

    assert result["kind"] == "macro"
    assert "строение/стена" in result["reason"] or "гладкая" in result["reason"]


def test_water_requires_mask_and_metric():
    scene = {"kind": "scene"}
    clue = {"label": "river or stream", "type": "water"}

    mask_only = {
        "objects": [{"label": "water", "area_percent": 6.4}],
        "metrics": {"water": 0.0},
    }
    ok, reason = validate_clue(clue, mask_only, scene)

    assert not ok
    assert "не подтверждена" in (reason or "")

    both = {
        "objects": [{"label": "water", "area_percent": 6.4}],
        "metrics": {"water": 4.1},
    }
    ok, reason = validate_clue(clue, both, scene)

    assert ok
    assert reason is None


def test_building_on_macro_is_rejected():
    frame = _macro_frame()
    scene = classify_frame(frame)
    clue = {"label": "building", "type": "building_ruin"}

    ok, reason = validate_clue(clue, frame, scene)

    assert not ok
    assert "макро" in (reason or "")


def test_canonical_entity_merges_pole_duplicates():
    assert canonical_entity("metal utility pole") == "utility_pole"
    assert canonical_entity("utility pole") == "utility_pole"
    assert canonical_entity("collapsed fence post") == "utility_pole"
    assert canonical_entity("river or stream") == "water"
    assert canonical_entity("path or track") == "path"


def _water_frame(*extra_objects: dict) -> dict:
    return {
        "objects": [
            {
                "label": "water",
                "area_percent": 6.4,
                "bbox": [0.1, 0.4, 0.9, 0.6],
                "confidence": 0.7,
            },
            *extra_objects,
        ],
        "metrics": {
            "sky": 8.0,
            "vegetation": 20.0,
            "water": 4.1,
            "smooth_lower": 12.0,
            "edge_density": 22.0,
            "horizon_ratio": 0.5,
        },
    }


def _water_clue(frame: dict) -> dict:
    clues = synthesize_frame(frame)

    return next(
        clue for clue in clues if clue["label"] == "river or stream"
    )


def test_water_width_is_undefined_without_scale():
    clue = _water_clue(_water_frame())
    width = clue["evidence"]["width"]

    assert width["width_class"] == "не определено"
    assert width["estimate_m"] is None
    assert width["scale_reference"] is None


def test_water_width_never_invents_meters_with_scale():
    frame = _water_frame({
        "label": "car",
        "area_percent": 2.0,
        "bbox": [0.4, 0.5, 0.6, 0.7],
        "confidence": 0.6,
    })
    width = _water_clue(frame)["evidence"]["width"]

    assert "автомобиль" in width["scale_reference"]
    assert width["width_class"] == "не определено"
    assert width["estimate_m"] is None


def _clue(label: str, type_name: str, **extra) -> dict:
    return {
        "label": label,
        "label_ru": label,
        "type": type_name,
        "resolvable": True,
        "timestamps": [1.0],
        **extra,
    }


def _golden() -> dict:
    return {
        "video": "test.mp4",
        "must_detect": [
            {"evidence": "река", "timecodes": ["6.0"]},
            {"evidence": "автомобиль", "timecodes": ["14.7"]},
            {"evidence": "тропинка", "timecodes": ["14.7"]},
        ],
        "must_not_detect": ["здание", "опора ЛЭП"],
    }


def test_golden_passes_when_all_found_and_no_phantoms():
    clues = [
        _clue("river or stream", "water"),
        _clue("car", "transport"),
        _clue("path or track", "terrain_trace"),
    ]
    result = evaluate_golden(clues, _golden())

    assert result["passed"] is True
    assert result["recall"] == 1.0
    assert result["phantom_hits"] == []


def test_golden_fails_on_missing_strong_clue():
    clues = [
        _clue("car", "transport"),
        _clue("path or track", "terrain_trace"),
    ]
    result = evaluate_golden(clues, _golden())

    assert result["passed"] is False
    assert result["recall"] < 1.0
    assert [item["evidence"] for item in result["must_detect_missing"]] == ["река"]


def test_golden_detects_phantom_building():
    clues = [
        _clue("river or stream", "water"),
        _clue("car", "transport"),
        _clue("path or track", "terrain_trace"),
        _clue("building", "building_ruin"),
    ]
    result = evaluate_golden(clues, _golden())

    assert result["passed"] is False
    assert result["phantom_hits"]
    assert result["phantom_hits"][0]["phantom"] == "здание"


def test_golden_ignores_texture_clues_for_phantoms():
    clues = [
        _clue("river or stream", "water"),
        _clue("car", "transport"),
        _clue("path or track", "terrain_trace"),
        _clue("building", "building_ruin", resolvable=False),
    ]
    result = evaluate_golden(clues, _golden())

    assert result["passed"] is True
    assert result["phantom_hits"] == []
