"""Гигиена визуальных улик (ТЗ 4.mp4, B1/B3/E1–E4).

Проверяются чистые правила: макро-кадры, соседство с автомобилем,
площадь/толщина рамки архитектуры, вода на металле и поселение без
дороги. Модели не запускаются.
"""

from __future__ import annotations

from app.services.visualAnalysisService import hygiene


def _frame(timestamp=10.0, scene="scene", objects=None, metrics=None):
    return {
        "timestamp": timestamp,
        "scene": {"kind": scene, "reason": "тест"},
        "objects": list(objects or []),
        "geo_clues": [],
        "detections": [],
        "metrics": dict(metrics or {}),
    }


def _object(label, area, confidence=0.8, bbox=None, **extra):
    item = {
        "label": label,
        "area_percent": area,
        "confidence": confidence,
    }

    if bbox is not None:
        item["bbox"] = bbox

    item.update(extra)

    return item


def test_macro_frame_rejects_architecture_and_water():
    frame = _frame(
        scene="macro",
        objects=[
            _object("wall", 50.0),
            _object("water", 40.0),
            _object("mountain", 30.0),
        ],
        metrics={"skin": 30.0, "metal": 60.0},
    )

    result = hygiene.apply([frame])

    assert frame["objects"] == []
    rejected = {item["label"] for item in result["rejected"]}

    assert {"wall", "water", "mountain"} <= rejected
    assert all(
        "макро" in item["reason"]
        for item in result["rejected"]
    )


def test_car_adjacency_rejects_baggage_architecture():
    car = _frame(
        timestamp=10.0,
        objects=[_object("car", 5.0)],
        metrics={"vegetation": 20.0},
    )
    baggage = _frame(
        timestamp=11.0,
        objects=[
            _object(
                "wall",
                40.0,
                confidence=0.8,
                bbox=[0.1, 0.1, 0.7, 0.7],
            )
        ],
        metrics={"vegetation": 20.0},
    )

    result = hygiene.apply([car, baggage])

    assert baggage["objects"] == []
    assert result["car_context_frames"] == 2
    assert any(
        "рядом автомобиль" in item["reason"]
        for item in result["rejected"]
    )


def test_thin_wall_bbox_is_rejected():
    frame = _frame(
        objects=[
            _object(
                "wall",
                20.0,
                confidence=0.9,
                bbox=[0.10, 0.10, 0.12, 0.12],
            )
        ]
    )

    result = hygiene.apply([frame])

    assert frame["objects"] == []
    assert any(
        "рамка" in item["reason"] or "полоса" in item["reason"]
        for item in result["rejected"]
    )


def test_water_on_metal_is_rejected():
    frame = _frame(
        objects=[_object("water", 30.0, confidence=0.7)],
        metrics={
            "water": 4.1,
            "vegetation": 20.0,
            "sky": 8.0,
            "horizon_ratio": 0.5,
            "gray": 80.0,
            "metal": 80.0,
            "saturation": 10.0,
        },
    )

    result = hygiene.apply([frame])

    assert frame["objects"] == []
    assert any(
        "металл" in item["reason"]
        for item in result["rejected"]
    )


def test_water_with_open_context_is_accepted():
    frame = _frame(
        objects=[_object("water", 6.4, confidence=0.7)],
        metrics={
            "water": 4.1,
            "vegetation": 20.0,
            "sky": 8.0,
            "horizon_ratio": 0.5,
            "metal": 0.0,
            "saturation": 60.0,
        },
    )

    result = hygiene.apply([frame])

    assert [item["label"] for item in frame["objects"]] == ["water"]
    assert result["accepted_clues"] == 0
    assert result["rejected"] == []


def test_settlement_requires_structure_and_road():
    frame = _frame(
        objects=[
            _object("abandoned village site near road", 5.0),
            _object("building", 10.0, confidence=0.8),
        ],
        metrics={"vegetation": 20.0},
    )

    result = hygiene.apply([frame])

    assert [item["label"] for item in frame["objects"]] == ["building"]
    assert any(
        "поселение не подтверждено" in item["reason"]
        for item in result["rejected"]
    )

    frame = _frame(
        objects=[
            _object("abandoned village site near road", 5.0),
            _object("building", 10.0, confidence=0.8),
            _object("path", 3.0, confidence=0.7),
        ],
        metrics={"vegetation": 20.0},
    )
    result = hygiene.apply([frame])

    assert "abandoned village site near road" in {
        item["label"] for item in frame["objects"]
    }
    assert result["rejected"] == []
