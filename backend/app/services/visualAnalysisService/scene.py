"""Классификация кадра: сцена или макро-план.

ТЗ 5.3 требует отделить общие планы (небо, горизонт, ландшафт,
дорога, вода) от макро-кадров (руки, монеты, крупные находки).
Детекции сцены на макро-кадрах запрещены: там допустима только
текстурная разметка, но не гео-улики.

Модуль работает по уже собранным объектам SegFormer и цветовым
метрикам, поэтому не требует отдельной модели и не тратит память.
"""

from __future__ import annotations


# Классы, которые действительно означают общий план. Строения и
# стены сюда не входят: на макро-кадре SegFormer часто принимает
# текстуру монет или ладони за стену.
SCENE_MARKER_LABELS = {
    "tree",
    "grass",
    "plant",
    "water",
    "river",
    "lake",
    "sea",
    "road",
    "path",
    "bridge",
    "car",
    "bus",
    "truck",
    "boat",
    "sky",
    "field",
}

# Строения и инфраструктура: сами по себе не доказывают общий план,
# но в сочетании с большой площадью выдают макро-текстуру.
STRUCTURE_LABELS = {
    "building",
    "house",
    "wall",
    "fence",
    "pole",
    "tower",
    "skyscraper",
    "castle",
    "church",
    "temple",
    "monument",
    "column",
    "fountain",
    "pier",
    "stadium",
    "arch",
}


def _areas(frame: dict) -> dict[str, float]:
    result: dict[str, float] = {}

    for item in frame.get("objects") or []:
        if not isinstance(item, dict):
            continue

        label = item.get("label")

        if not label:
            continue

        result[label] = result.get(label, 0.0) + float(
            item.get("area_percent") or 0.0
        )

    return result


def _sum(areas: dict[str, float], labels: set[str]) -> float:
    return round(sum(value for label, value in areas.items() if label in labels), 2)


def classify_frame(frame: dict) -> dict:
    """Вернуть ``kind`` = ``scene`` или ``macro`` с объяснением.

    Правила намеренно консервативные: макро-кадр получает только
    тот кадр, где нет ни одного сценового класса и при этом есть
    крупная «стена»/«здание» либо почти гладкая текстура. Это
    защищает от фантомов на кадрах с монетами, но не мешает
    обычным лесным и дорожным кадрам.
    """

    areas = _areas(frame)
    metrics = frame.get("metrics") or {}

    scene_area = _sum(areas, SCENE_MARKER_LABELS)
    structure_area = _sum(areas, STRUCTURE_LABELS)

    sky = float(metrics.get("sky") or 0.0)
    vegetation = float(metrics.get("vegetation") or 0.0)
    water = float(metrics.get("water") or 0.0)
    smooth_lower = float(metrics.get("smooth_lower") or 0.0)
    edge_density = float(metrics.get("edge_density") or 0.0)
    horizon = float(metrics.get("horizon_ratio") or 0.0)
    skin = float(metrics.get("skin") or 0.0)
    metal = float(metrics.get("metal") or 0.0)

    reasons: list[str] = []
    kind = "scene"

    if (
        scene_area < 1.5
        and sky < 2.0
        and vegetation < 3.0
        and water < 3.0
    ):
        kind = "macro"
        reasons.append(
            "нет сценовых классов (небо, растительность, вода, дорога)"
        )

    if structure_area >= 40.0 and scene_area < 2.0:
        kind = "macro"
        reasons.append(
            f"строение/стена занимает {structure_area:.0f}% кадра "
            "при отсутствии сцены"
        )

    if smooth_lower >= 85.0 and edge_density <= 6.0 and scene_area < 2.0:
        kind = "macro"
        reasons.append(
            "почти гладкая нижняя часть кадра без сценовых классов"
        )

    if edge_density <= 3.0 and scene_area < 2.0:
        kind = "macro"
        reasons.append("почти нет краёв: макро-текстура или сильный расфокус")

    # Макро-оверрайд по коже и металлу (ТЗ 4.mp4, B1). Ладонь, монеты,
    # металлическая пластина и багажник дают крупные площади кожи и
    # серого блика, но не являются сценой. Порог намеренно высокий,
    # чтобы не задеть обычные кадры усадьбы и леса.
    if scene_area < 45.0 and (
        (skin >= 12.0 and metal >= 20.0)
        or metal >= 55.0
        or skin >= 25.0
    ):
        kind = "macro"
        reasons.append(
            "макро-план: кожа/металл занимают "
            f"{skin:.0f}% и {metal:.0f}% кадра"
        )

    score = min(
        1.0,
        scene_area / 30.0
        + sky / 20.0
        + vegetation / 30.0
        + water / 20.0
        + (0.15 if 0.2 <= horizon <= 0.85 else 0.0),
    )

    return {
        "kind": kind,
        "score": round(score, 3),
        "scene_area": scene_area,
        "structure_area": structure_area,
        "markers": {
            label: round(value, 2)
            for label, value in areas.items()
            if label in SCENE_MARKER_LABELS
        },
        "reason": "; ".join(reasons) if reasons else "есть сценовые классы",
    }


def is_scene(frame: dict) -> bool:
    """Короткая проверка для фильтров."""

    return classify_frame(frame)["kind"] == "scene"


__all__ = [
    "SCENE_MARKER_LABELS",
    "STRUCTURE_LABELS",
    "classify_frame",
    "is_scene",
]
