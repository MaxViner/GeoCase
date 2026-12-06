"""Гео-улики из семантической разметки, метрик и валидации.

Grounding DINO в slim-образе недоступен, но SegFormer и цветовые
метрики остаются. Этот модуль превращает их в улики того же формата,
что и тяжёлый детектор, но только после пиксельной проверки:

- река/ручей — маска воды + цветовая метрика;
- автомобиль — маска транспорта;
- берёза, хвойные, лиственные — маска дерева + цветовые признаки;
- трава — маска травы + цвет/состояние и примерный возраст;
- дорога и тропинка — маска дороги/тропы или метрики покрытия;
- остатки строения — только маска стены/строения на сцене.

Макро-кадры (руки, монеты, находки) не дают гео-улик: для них
возвращается только строка отбраковки. Так «стена» на кадре с
монетами не становится зацепкой.
"""

from __future__ import annotations

from app.services.geoInspectorService.geoClues.summary import frame_summary
from app.services.visualAnalysisService.scene import classify_frame
from app.services.visualAnalysisService.validation import (
    BUILDING_LABELS,
    CAR_LABELS,
    GRASS_LABELS,
    POLE_LABELS,
    SETTLEMENT_LABELS,
    TREE_LABELS,
    WATER_LABELS,
    canonical_entity,
    has_car,
    has_road,
    has_structure,
    has_vegetation,
    has_water,
    validate_clue,
)


ROAD_OBJECT_LABELS = {"road", "bridge"}
PATH_OBJECT_LABELS = {"path"}
RUIN_OBJECT_LABELS = {"wall"}
TERRAIN_LABELS = {"earth", "rock", "sand", "field"}

LABELS_RU = {
    "asphalt road or dirt road": "Асфальтовая или грунтовая дорога",
    "path or track": "Тропинка или колея",
    "ruined house or wall remains": "Остатки дома или стены",
    "open ground with stones": "Открытая земля с камнями",
    "river or stream": "Река или ручей",
    "car": "Автомобиль",
    "birch": "Берёза",
    "conifers": "Хвойные деревья",
    "broadleaf trees": "Лиственные деревья",
    "grass": "Трава",
}

# Состояния травы: цвет + примерный возраст. Это фено-марка, а не
# просто «трава есть» (ТЗ 3 и P1).
GRASS_STATES = {
    "green": "зелёная, молодые побеги текущего сезона",
    "dry": "сухая или жёлтая, прошлогодняя подстилка или отцветающая",
    "mixed": "смешанная: зелёные побеги и сухая подстилка",
}


def _union_bbox(objects: list[dict]) -> list[float] | None:
    boxes = [
        item.get("bbox")
        for item in objects
        if isinstance(item.get("bbox"), list)
        and len(item["bbox"]) == 4
    ]

    if not boxes:
        return None

    return [
        round(min(box[0] for box in boxes), 4),
        round(min(box[1] for box in boxes), 4),
        round(max(box[2] for box in boxes), 4),
        round(max(box[3] for box in boxes), 4),
    ]


def _area(objects: list[dict]) -> float:
    return sum(
        float(item.get("area_percent") or 0.0)
        for item in objects
    )


def _confidence(objects: list[dict], floor: float = 0.45) -> float:
    values = [
        float(item.get("confidence") or 0.0)
        for item in objects
    ]

    return round(min(0.9, max([floor, *values])), 3)


def _clue(
    *,
    label: str,
    type_name: str,
    priority: str,
    confidence: float,
    bbox: list[float] | None,
    description: str,
    visibility: float,
    source: str,
    evidence: dict | None = None,
) -> dict:
    return {
        "label": label,
        "label_ru": LABELS_RU.get(label, label),
        "confidence": confidence,
        "bbox": bbox or [0.0, 0.0, 1.0, 1.0],
        "polygon": None,
        "visibility_fraction": round(max(0.0, min(1.0, visibility)), 3),
        "shape_complexity": 0.0,
        "description": description,
        "type": type_name,
        "match_priority": priority,
        "is_strong": priority == "high",
        "segmented": True,
        "mask_area": None,
        "bbox_area": None,
        "source": source,
        "pixel_validated": True,
        "evidence": evidence or {},
    }


def _rejection(
    frame: dict,
    *,
    label: str,
    type_name: str,
    reason: str,
    scene: dict,
    source: str = "validation",
) -> dict:
    return {
        "timestamp": frame.get("timestamp"),
        "artifact": frame.get("artifact"),
        "label": label,
        "label_ru": LABELS_RU.get(label, label),
        "type": type_name,
        "reason": reason,
        "frame_kind": scene.get("kind"),
        "scene_reason": scene.get("reason"),
        "source": source,
    }


def _by_label(objects: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}

    for item in objects:
        if not isinstance(item, dict) or not item.get("label"):
            continue

        result.setdefault(item["label"], []).append(item)

    return result


def _grass_state(metrics: dict) -> tuple[str, str] | None:
    green = float(metrics.get("green_grass") or 0.0)
    dry = float(metrics.get("dry_grass") or 0.0)

    if green >= 8 and green >= dry * 1.25:
        return "green", GRASS_STATES["green"]

    if dry >= 8 and dry >= green * 1.25:
        return "dry", GRASS_STATES["dry"]

    if green >= 3 or dry >= 3:
        return "mixed", GRASS_STATES["mixed"]

    return None


def _water_width(frame: dict, water_area: float) -> dict:
    """Класс и осторожный интервал ширины водоёма (ТЗ 4.4, кейс 5).

    Точная ширина возможна только при калибровке по масштабному
    объекту. Пока надёжной калибровки нет, ``estimate_m`` остаётся
    ``None``, а ``width_class`` — «не определено». Дополнительно
    даётся ``width_hint_m`` — широкий поисковый интервал по геометрии
    маски (какую реку вообще искать на карте), а не измеренная
    ширина. Он явно помечен ``width_source="visual_geometry"``.
    """

    objects = [
        item
        for item in frame.get("objects") or []
        if isinstance(item, dict) and item.get("label")
    ]
    by_label = _by_label(objects)
    references: list[str] = []

    if _area([i for label in CAR_LABELS for i in by_label.get(label, [])]) >= 1.0:
        references.append("автомобиль")

    if _area([i for label in ROAD_OBJECT_LABELS for i in by_label.get(label, [])]) >= 1.0:
        references.append("дорога")

    if _area([i for label in TREE_LABELS for i in by_label.get(label, [])]) >= 5.0:
        references.append("деревья")

    if water_area >= 25.0:
        scene_hint = "широкая"
    elif water_area >= 8.0:
        scene_hint = "средняя"
    else:
        scene_hint = "узкая"

    water_objects = [
        item
        for label in WATER_LABELS
        for item in by_label.get(label, [])
    ]
    water_box = _union_bbox(water_objects)
    width_hint = None
    river_like = False

    if water_box:
        span_x = water_box[2] - water_box[0]
        span_y = water_box[3] - water_box[1]
        # Водная полоса почти во всю ширину кадра и заметной высоты:
        # это скорее река/берег, чем лужа или блик.
        river_like = span_x >= 0.55 and span_y >= 0.08

        if scene_hint == "широкая" or water_area >= 20.0:
            width_hint = [40, 120]
        elif river_like:
            width_hint = [20, 60]
        elif scene_hint == "средняя":
            width_hint = [12, 45]
        else:
            width_hint = [4, 20]

    parallel_path = False
    path_box = _union_bbox([
        item
        for label in PATH_OBJECT_LABELS
        for item in by_label.get(label, [])
    ])

    if water_box and path_box:
        # Тропа в том же кадре и рядом с водой (по вертикали или
        # горизонтали) — кандидат в «параллельную реке» геометрию.
        gap_x = max(0.0, max(water_box[0], path_box[0]) - min(water_box[2], path_box[2]))
        gap_y = max(0.0, max(water_box[1], path_box[1]) - min(water_box[3], path_box[3]))
        parallel_path = gap_x <= 0.25 and gap_y <= 0.25

    return {
        "type": "водоём",
        "width_class": "не определено",
        "estimate_m": None,
        "width_hint_m": width_hint,
        "width_source": "visual_geometry" if width_hint else None,
        "river_like": river_like,
        "parallel_path": parallel_path,
        "scene_hint": scene_hint,
        "scale_reference": references or None,
        "note": (
            "width_hint_m — поисковый интервал по геометрии маски, "
            "а не измеренная ширина. Для метров нужен масштабный "
            "объект (разметка, автомобиль, человек, ствол) и "
            "геометрия берега."
        ),
    }


def _candidate_clues(frame: dict) -> list[dict]:
    """Собрать кандидатов в улики без валидации."""

    objects = [
        item
        for item in frame.get("objects") or []
        if isinstance(item, dict) and item.get("label")
    ]
    metrics = frame.get("metrics") or {}
    by_label = _by_label(objects)
    clues: list[dict] = []

    # ── Дорога и тропинка ─────────────────────────────────────────
    road_objects = [
        item
        for label in ROAD_OBJECT_LABELS
        for item in by_label.get(label, [])
    ]
    path_objects = [
        item
        for label in PATH_OBJECT_LABELS
        for item in by_label.get(label, [])
    ]
    road_area = _area(road_objects)
    path_area = _area(path_objects)
    asphalt = float(metrics.get("asphalt") or 0.0)
    smooth_lower = float(metrics.get("smooth_lower") or 0.0)
    gray_lower = float(metrics.get("gray_lower") or 0.0)
    vegetation = float(metrics.get("vegetation") or 0.0)

    if road_area >= 1.0:
        clues.append(_clue(
            label="asphalt road or dirt road",
            type_name="terrain_trace",
            priority="medium",
            confidence=_confidence(road_objects),
            bbox=_union_bbox(road_objects),
            description=(
                "Семантическая разметка выделяет дорогу. Проверьте её "
                "направление, покрытие и примыкания по соседним кадрам."
            ),
            visibility=road_area / 100,
            source="segformer",
            evidence={"road_mask": round(road_area, 2)},
        ))

    if path_area >= 1.0:
        clues.append(_clue(
            label="path or track",
            type_name="terrain_trace",
            priority="medium",
            confidence=_confidence(path_objects),
            bbox=_union_bbox(path_objects),
            description=(
                "Разметка выделяет тропинку или колею. Это локальный "
                "признак: сравните её с дорогой и берегом на соседних "
                "кадрах."
            ),
            visibility=path_area / 100,
            source="segformer",
            evidence={"path_mask": round(path_area, 2)},
        ))

    if not road_objects and not path_objects and (
        asphalt >= 14.0
        and smooth_lower >= 22.0
        and gray_lower >= 20.0
        and vegetation <= 45.0
    ):
        clues.append(_clue(
            label="asphalt road or dirt road",
            type_name="terrain_trace",
            priority="medium",
            confidence=round(
                min(0.7, 0.35 + asphalt / 100 + smooth_lower / 200),
                3,
            ),
            bbox=[0.0, 0.5, 1.0, 1.0],
            description=(
                "Нижняя часть кадра занята ровной серой поверхностью "
                "с признаками покрытия: вероятна дорога или плотный "
                "грунт. Нужен кадр с обочиной или разметкой."
            ),
            visibility=smooth_lower / 100,
            source="metrics",
            evidence={
                "asphalt_metric": round(asphalt, 2),
                "smooth_lower": round(smooth_lower, 2),
            },
        ))

    # ── Вода ─────────────────────────────────────────────────────
    water_objects = [
        item
        for label in WATER_LABELS
        for item in by_label.get(label, [])
    ]
    water_area = _area(water_objects)
    water_metric = float(metrics.get("water") or 0.0)

    if water_area >= 2.0 and water_metric >= 2.0:
        clues.append(_clue(
            label="river or stream",
            type_name="water",
            priority="high",
            confidence=_confidence(water_objects, floor=0.5),
            bbox=_union_bbox(water_objects),
            description=(
                f"Маска воды ({water_area:.1f}% кадра) согласуется с "
                f"цветовой метрикой ({water_metric:.1f}%). Виден "
                "открытый водный объект: река, ручей или пруд. Для "
                "привязки нужны изгиб берега и направление течения."
            ),
            visibility=water_area / 100,
            source="segformer+metrics",
            evidence={
                "water_mask": round(water_area, 2),
                "water_metric": round(water_metric, 2),
                "width": _water_width(frame, water_area),
            },
        ))

    # ── Автомобиль ───────────────────────────────────────────────
    car_objects = [
        item
        for label in CAR_LABELS
        for item in by_label.get(label, [])
    ]
    car_area = _area(car_objects)

    if car_area >= 1.0:
        clues.append(_clue(
            label="car",
            type_name="transport",
            priority="high",
            confidence=_confidence(car_objects, floor=0.5),
            bbox=_union_bbox(car_objects),
            description=(
                "Разметка уверенно выделяет автомобиль. Марка, цвет и "
                "ракурс могут помочь сопоставить кадр с соседними "
                "фрагментами, но не дают координат."
            ),
            visibility=car_area / 100,
            source="segformer",
            evidence={"car_mask": round(car_area, 2)},
        ))

    # ── Деревья и трава ──────────────────────────────────────────
    tree_objects = [
        item
        for label in TREE_LABELS
        for item in by_label.get(label, [])
    ]
    tree_area = _area(tree_objects)
    birch = float(metrics.get("birch_bark") or 0.0)
    conifer = float(metrics.get("conifer") or 0.0)
    broadleaf = float(metrics.get("broadleaf") or 0.0)

    if tree_area >= 5.0:
        if birch >= 1.5:
            clues.append(_clue(
                label="birch",
                type_name="flora",
                priority="medium",
                confidence=round(min(0.8, 0.45 + birch / 40), 3),
                bbox=_union_bbox(tree_objects),
                description=(
                    f"В кронах есть светлые стволы ({birch:.1f}% кадра) — "
                    "признак берёзы. Проверьте белый ствол и форму "
                    "листа на крупном плане."
                ),
                visibility=tree_area / 100,
                source="segformer+metrics",
                evidence={"tree_mask": round(tree_area, 2), "birch": round(birch, 2)},
            ))

        if conifer >= 5.0:
            clues.append(_clue(
                label="conifers",
                type_name="flora",
                priority="medium",
                confidence=round(min(0.8, 0.4 + conifer / 40), 3),
                bbox=_union_bbox(tree_objects),
                description=(
                    f"Тёмная зелень и конусовидные кроны ({conifer:.1f}% "
                    "кадра) — признак хвойных: ели или сосны. Это "
                    "фено-марка лесной зоны, а не точный вид."
                ),
                visibility=tree_area / 100,
                source="segformer+metrics",
                evidence={"tree_mask": round(tree_area, 2), "conifer": round(conifer, 2)},
            ))

        if broadleaf >= 5.0:
            clues.append(_clue(
                label="broadleaf trees",
                type_name="flora",
                priority="low",
                confidence=round(min(0.7, 0.35 + broadleaf / 50), 3),
                bbox=_union_bbox(tree_objects),
                description=(
                    f"Светлая зелень ({broadleaf:.1f}% кадра) — признак "
                    "лиственных пород. Вместе с берёзой и хвойными "
                    "описывает смешанный лес."
                ),
                visibility=tree_area / 100,
                source="segformer+metrics",
                evidence={"tree_mask": round(tree_area, 2), "broadleaf": round(broadleaf, 2)},
            ))

    grass_objects = [
        item
        for label in GRASS_LABELS
        for item in by_label.get(label, [])
    ]
    grass_area = _area(grass_objects)
    state = _grass_state(metrics)

    if grass_area >= 5.0 and state:
        state_code, state_text = state
        clues.append(_clue(
            label="grass",
            type_name="phenology",
            priority="medium" if state_code == "dry" else "low",
            confidence=round(min(0.85, 0.5 + grass_area / 200), 3),
            bbox=_union_bbox(grass_objects),
            description=(
                f"Травяной покров: {state_text}. Маска травы "
                f"{grass_area:.1f}% кадра. Состояние привязано к "
                "таймкоду кадра и сезону; это фено-марка, а не "
                "ботаническое определение."
            ),
            visibility=grass_area / 100,
            source="segformer+metrics",
            evidence={
                "grass_mask": round(grass_area, 2),
                "green_grass": round(float(metrics.get("green_grass") or 0.0), 2),
                "dry_grass": round(float(metrics.get("dry_grass") or 0.0), 2),
                "state": state_code,
            },
        ))

    # ── Остатки строения и придорожная текстура ───────────────────
    ruin_objects = [
        item
        for label in RUIN_OBJECT_LABELS
        for item in by_label.get(label, [])
    ]
    building_objects = [
        item
        for label in BUILDING_LABELS
        for item in by_label.get(label, [])
    ]
    ruin_area = _area(ruin_objects)
    building_area = _area(building_objects)
    abandonment = (
        vegetation >= 8.0
        or bool(by_label.get("earth"))
        or bool(by_label.get("rock"))
        or bool(by_label.get("wall"))
    )

    if ruin_area >= 1.0 or (building_area >= 1.0 and abandonment):
        source_objects = ruin_objects or building_objects
        clues.append(_clue(
            label="ruined house or wall remains",
            type_name="building_ruin",
            priority="high",
            confidence=_confidence(source_objects),
            bbox=_union_bbox(source_objects),
            description=(
                "В кадре видны стена, кладка или контур строения, а "
                "рядом растительность, камни или открытая земля. Это "
                "признак заброшенного строения или фундамента."
            ),
            visibility=(ruin_area + building_area) / 100,
            source="segformer",
            evidence={
                "structure_mask": round(ruin_area + building_area, 2),
            },
        ))

    terrain_objects = [
        item
        for label in TERRAIN_LABELS
        for item in by_label.get(label, [])
    ]
    terrain_area = _area(terrain_objects)

    if terrain_area >= 3.0 and not any(
        item["type"] == "building_ruin" for item in clues
    ):
        clues.append(_clue(
            label="open ground with stones",
            type_name="terrain_trace",
            priority="low",
            confidence=_confidence(terrain_objects, floor=0.35),
            bbox=_union_bbox(terrain_objects),
            description=(
                "Открытая земля, камни или поле. Сами по себе это "
                "слабый признак, но вместе с дорогой он описывает "
                "придорожный ландшафт."
            ),
            visibility=terrain_area / 100,
            source="segformer",
            evidence={"terrain_mask": round(terrain_area, 2)},
        ))

    # ── Слабые инфраструктурные кандидаты ────────────────────────
    for label in POLE_LABELS:
        objects = by_label.get(label, [])

        if objects:
            clues.append(_clue(
                label=label,
                type_name="infrastructure",
                priority="low",
                confidence=_confidence(objects, floor=0.35),
                bbox=_union_bbox(objects),
                description=(
                    "Опора или столб ограды: типовой элемент, который "
                    "редко позволяет опознать место. Остаётся текстурой "
                    "сцены, а не главной зацепкой."
                ),
                visibility=_area(objects) / 100,
                source="segformer",
            ))

    return clues


def _macro_rejections(frame: dict, scene: dict) -> list[dict]:
    """Строки отбраковки для фантомов на макро-кадрах."""

    if scene.get("kind") != "macro":
        return []

    result = []

    for item in frame.get("objects") or []:
        if not isinstance(item, dict):
            continue

        label = item.get("label")

        if label not in BUILDING_LABELS | POLE_LABELS | SETTLEMENT_LABELS:
            continue

        result.append(_rejection(
            frame,
            label=label,
            type_name=(
                "infrastructure"
                if label in POLE_LABELS
                else "settlement_trace"
                if label in SETTLEMENT_LABELS
                else "building_ruin"
            ),
            reason=(
                "макро-кадр: детекция сцены запрещена; "
                + (scene.get("reason") or "нет сценовых классов")
            ),
            scene=scene,
        ))

    return result


def synthesize_frame_with_rejections(
    frame: dict,
) -> tuple[list[dict], list[dict]]:
    """Построить улики кадра и отдельно — строки отбраковки."""

    scene = frame.get("scene") or classify_frame(frame)
    frame["scene"] = scene

    if scene.get("kind") != "scene":
        return [], _macro_rejections(frame, scene)

    candidates = _candidate_clues(frame)
    accepted: list[dict] = []
    rejected: list[dict] = []

    for clue in candidates:
        ok, reason = validate_clue(clue, frame, scene)

        if ok:
            accepted.append(clue)
        else:
            rejected.append(_rejection(
                frame,
                label=str(clue.get("label") or ""),
                type_name=str(clue.get("type") or "other"),
                reason=reason or "нет объективного подтверждения",
                scene=scene,
                source=str(clue.get("source") or "validation"),
            ))

    # Явные причины для кандидатов, которые не дошли до списка:
    # маска воды без цветовой метрики, светлые стволы без маски дерева.
    metrics = frame.get("metrics") or {}
    by_label = _by_label([
        item
        for item in frame.get("objects") or []
        if isinstance(item, dict)
    ])

    water_objects = [
        item
        for label in WATER_LABELS
        for item in by_label.get(label, [])
    ]
    water_area = _area(water_objects)
    water_metric = float(metrics.get("water") or 0.0)

    if (water_area >= 2.0 or water_metric >= 8.0) and not has_water(frame):
        rejected.append(_rejection(
            frame,
            label="river or stream",
            type_name="water",
            reason=(
                "вода не подтверждена одновременно маской и цветом "
                f"(маска {water_area:.1f}%, цвет {water_metric:.1f}%); "
                "вероятен блик металла или тень"
            ),
            scene=scene,
        ))

    tree_objects = [
        item
        for label in TREE_LABELS
        for item in by_label.get(label, [])
    ]
    tree_area = _area(tree_objects)
    birch = float(metrics.get("birch_bark") or 0.0)

    if birch >= 2.0 and tree_area < 5.0:
        rejected.append(_rejection(
            frame,
            label="birch",
            type_name="flora",
            reason=(
                "светлые стволы без маски дерева: цветовой признак "
                "не подтверждён растительностью"
            ),
            scene=scene,
        ))

    return accepted, rejected


def synthesize_frame(frame: dict) -> list[dict]:
    """Построить подтверждённые улики одного кадра."""

    clues, _ = synthesize_frame_with_rejections(frame)
    return clues


def _deduplicate(clues: list[dict]) -> list[dict]:
    """Слить дубли одной физической сущности (ТЗ 5.5)."""

    merged: dict[str, dict] = {}

    for clue in clues:
        key = canonical_entity(str(clue.get("label") or ""))
        current = merged.get(key)

        if current is None:
            merged[key] = clue
            continue

        if float(clue.get("confidence") or 0.0) > float(
            current.get("confidence") or 0.0
        ):
            merged[key] = clue

    return list(merged.values())


def merge_into_frames(frames: list[dict]) -> dict:
    """Добавить улики в кадры, проверить существующие и собрать отказ.

    Возвращает словарь со счётчиками и списком строк отбраковки.
    Существующие улики детектора не заменяются: при совпадении
    сущности остаётся более уверенная.
    """

    added = 0
    rejected: list[dict] = []
    scene_frames = 0
    macro_frames = 0

    for frame in frames:
        scene = frame.get("scene") or classify_frame(frame)
        frame["scene"] = scene

        if scene.get("kind") == "scene":
            scene_frames += 1
        else:
            macro_frames += 1

        existing = [
            item
            for item in frame.get("geo_clues") or []
            if isinstance(item, dict)
        ]
        kept: list[dict] = []

        for clue in existing:
            ok, reason = validate_clue(clue, frame, scene)

            if ok:
                kept.append(clue)
                continue

            rejected.append(_rejection(
                frame,
                label=str(clue.get("label") or ""),
                type_name=str(clue.get("type") or "other"),
                reason=reason or "нет объективного подтверждения",
                scene=scene,
                source=str(clue.get("source") or "detector"),
            ))

        synthetic, frame_rejected = synthesize_frame_with_rejections(frame)
        rejected.extend(frame_rejected)

        merged = _deduplicate(kept + synthetic)
        added += max(0, len(merged) - len(kept))
        frame["geo_clues"] = merged
        frame["clue_rejections"] = frame_rejected
        frame["frame_summary"] = (
            frame_summary(merged)
            if merged
            else _macro_summary(scene)
        )

    return {
        "added": added,
        "rejected": rejected,
        "scene_frames": scene_frames,
        "macro_frames": macro_frames,
    }


def _macro_summary(scene: dict) -> dict:
    """Краткая сводка для кадра без гео-улик."""

    if scene.get("kind") == "macro":
        text = (
            "Макро-план: гео-улики не заводятся, допустима только "
            "текстурная разметка."
        )
        terrain = "macro"
        terrain_ru = "макро-план (находка)"
    else:
        text = "Подтверждённых гео-улик нет."
        terrain = "unknown"
        terrain_ru = "не определён"

    return {
        "has_strong_clues": False,
        "strong_clue_count": 0,
        "weak_clue_count": 0,
        "dominant_terrain": terrain,
        "dominant_terrain_ru": terrain_ru,
        "suggested_next_step": (
            "Собрать общий план с горизонтом, дорогой или водой."
        ),
        "summary_text": text,
        "top_clue": None,
    }


__all__ = [
    "merge_into_frames",
    "synthesize_frame",
    "synthesize_frame_with_rejections",
]
