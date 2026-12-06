"""Пиксельная валидация гео-улик и канонические сущности.

ТЗ 5.1: утверждение «в кадре X» заводится как улика только при
подтверждении объективным каналом — маской воды, маской строения,
семантикой дороги или детекцией транспорта. Текст описывает,
маски и метрики доказывают.

ТЗ 5.5: одна физическая сущность — одна улика. Здесь же лежит
``canonical_entity``: по нему Конспект сливает дубли вроде
«металлическая опора ЛЭП» и «опора ЛЭП или связи».
"""

from __future__ import annotations


WATER_LABELS = {
    "water",
    "river",
    "lake",
    "sea",
    "water body edge",
    "river or stream",
}

MOUNTAIN_LABELS = {
    "mountain",
    "mountains",
    "mountain range",
    "hill",
    "cliff",
    "rocky mountain",
}

CAR_LABELS = {
    "car",
    "bus",
    "truck",
    "boat",
}

TREE_LABELS = {
    "tree",
    "plant",
    "birch",
    "conifers",
    "broadleaf trees",
}

GRASS_LABELS = {
    "grass",
}

ROAD_LABELS = {
    "road",
    "path",
    "bridge",
    "asphalt road or dirt road",
    "path or track",
    "old stone path",
    "road embankment or cutting",
    "road junction or side road",
}

BUILDING_LABELS = {
    "building",
    "house",
    "wall",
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
    "ruined house or wall remains",
    "remnants of foundation in grass",
    "exposed brickwork",
    "boarded-up windows",
    "wooden shutters",
    "old wooden house with mezzanine",
    "wooden balcony with columns",
    "overgrown clearing with rectangular outline",
    "large boulders or stones on ground",
}

POLE_LABELS = {
    "metal utility pole",
    "utility pole",
    "collapsed fence post",
    "guardrail",
}

SETTLEMENT_LABELS = {
    "abandoned village site near road",
    "old fruit trees among wild growth",
}

# Минимальные площади масок, ниже которых класс считается шумом.
MIN_WATER_AREA = 2.0
MIN_STRUCTURE_AREA = 1.0
MIN_ROAD_AREA = 1.0
MIN_CAR_AREA = 1.0
MIN_VEGETATION_AREA = 3.0


def _areas(frame: dict) -> dict[str, float]:
    result: dict[str, float] = {}

    for item in frame.get("objects") or []:
        if not isinstance(item, dict) or not item.get("label"):
            continue

        label = item["label"]
        result[label] = result.get(label, 0.0) + float(
            item.get("area_percent") or 0.0
        )

    return result


def _area(areas: dict[str, float], labels: set[str]) -> float:
    return round(sum(value for label, value in areas.items() if label in labels), 2)


def evidence(frame: dict) -> dict:
    """Собрать объективные подтверждения по кадру."""

    areas = _areas(frame)
    metrics = frame.get("metrics") or {}

    water_mask = _area(areas, {"water", "river", "lake", "sea"})
    structure_mask = _area(areas, BUILDING_LABELS)
    road_mask = _area(areas, {"road", "path", "bridge"})
    car_mask = _area(areas, CAR_LABELS)
    vegetation_mask = _area(areas, TREE_LABELS | GRASS_LABELS)

    return {
        "water_mask": water_mask,
        "water_metric": round(float(metrics.get("water") or 0.0), 2),
        "structure_mask": structure_mask,
        "road_mask": road_mask,
        "asphalt_metric": round(float(metrics.get("asphalt") or 0.0), 2),
        "smooth_lower": round(float(metrics.get("smooth_lower") or 0.0), 2),
        "gray_lower": round(float(metrics.get("gray_lower") or 0.0), 2),
        "car_mask": car_mask,
        "vegetation_mask": vegetation_mask,
        "vegetation_metric": round(float(metrics.get("vegetation") or 0.0), 2),
        "sky_metric": round(float(metrics.get("sky") or 0.0), 2),
        "horizon_ratio": round(float(metrics.get("horizon_ratio") or 0.0), 3),
        "upper_texture": round(float(metrics.get("upper_texture") or 0.0), 2),
        "gray_metric": round(float(metrics.get("gray") or 0.0), 2),
        "saturation_metric": round(float(metrics.get("saturation") or 0.0), 2),
        "skin_metric": round(float(metrics.get("skin") or 0.0), 2),
        "metal_metric": round(float(metrics.get("metal") or 0.0), 2),
    }


def has_outdoor_context(frame: dict) -> bool:
    """Есть ли открытый контекст: растительность, небо или горизонт."""

    metrics = frame.get("metrics") or {}

    # Старые/минимальные кадры могут не иметь этих метрик. Тогда
    # контекст неизвестен, и мы не отбраковываем воду только из-за
    # отсутствия полей.
    if not any(
        key in metrics
        for key in ("vegetation", "sky", "horizon_ratio")
    ):
        return True

    data = evidence(frame)

    return (
        data["vegetation_metric"] >= 5.0
        or data["sky_metric"] >= 3.0
        or 0.15 <= data["horizon_ratio"] <= 0.85
    )


def is_metal_like(frame: dict) -> bool:
    """Кадр похож на крупный серый металл/блик, а не на воду/гору."""

    data = evidence(frame)

    return (
        data["gray_metric"] >= 55.0
        and data["saturation_metric"] <= 35.0
    )


def has_water(frame: dict) -> bool:
    """Вода подтверждена маской, цветом и открытым контекстом.

    Одна маска без метрики ловит блики металла и серебристый кузов;
    одна метрика без маски ловит синюю одежду и тени. Нужны обе, а
    также открытый контекст (берег, растительность, небо) и не
    металлическая текстура (ТЗ 4.mp4, E3).
    """

    data = evidence(frame)
    horizon_known = "horizon_ratio" in (frame.get("metrics") or {})

    return (
        data["water_mask"] >= MIN_WATER_AREA
        and data["water_metric"] >= 2.0
        and has_outdoor_context(frame)
        and (
            not horizon_known
            or 0.15 <= data["horizon_ratio"] <= 0.80
        )
        and not is_metal_like(frame)
    )


def has_mountain(frame: dict) -> bool:
    """Гора подтверждена небом, горизонтом и верхней текстурой (B3)."""

    data = evidence(frame)

    return (
        data["sky_metric"] >= 5.0
        and 0.15 <= data["horizon_ratio"] <= 0.70
        and data["upper_texture"] >= 12.0
    )


def has_structure(frame: dict) -> bool:
    return evidence(frame)["structure_mask"] >= MIN_STRUCTURE_AREA


def has_road(frame: dict) -> bool:
    data = evidence(frame)

    return (
        data["road_mask"] >= MIN_ROAD_AREA
        or (
            data["asphalt_metric"] >= 14.0
            and data["smooth_lower"] >= 22.0
            and data["gray_lower"] >= 20.0
        )
    )


def has_car(frame: dict) -> bool:
    return evidence(frame)["car_mask"] >= MIN_CAR_AREA


def has_vegetation(frame: dict) -> bool:
    data = evidence(frame)

    return (
        data["vegetation_mask"] >= MIN_VEGETATION_AREA
        or data["vegetation_metric"] >= 8.0
    )


def validate_clue(
    clue: dict,
    frame: dict,
    scene: dict,
) -> tuple[bool, str | None]:
    """Проверить улику объективным каналом.

    Возвращает ``(True, None)`` для подтверждённой улики и
    ``(False, причина)`` для строки отбраковки.
    """

    if not isinstance(clue, dict):
        return False, "улика не является объектом"

    if scene.get("kind") != "scene":
        return False, (
            "макро-кадр: детекции сцены запрещены "
            f"({scene.get('reason') or 'нет сценовых классов'})"
        )

    label = str(clue.get("label") or "")
    type_name = str(clue.get("type") or "")
    source = str(clue.get("source") or "")
    confidence = float(clue.get("confidence") or 0.0)

    if label in WATER_LABELS or type_name == "water":
        if has_water(frame):
            return True, None

        data = evidence(frame)

        if is_metal_like(frame):
            return False, (
                "вода не подтверждена: серый металл/блик "
                f"(серое {data['gray_metric']:.0f}%, "
                f"насыщенность {data['saturation_metric']:.0f}%)"
            )

        if not has_outdoor_context(frame):
            return False, "вода не подтверждена: нет открытого контекста (берег/небо)"

        if not 0.15 <= data["horizon_ratio"] <= 0.80:
            return False, (
                "вода не подтверждена: горизонт вне диапазона "
                f"({data['horizon_ratio']:.2f})"
            )

        return False, (
            "вода не подтверждена одновременно маской и цветом "
            f"(маска {data['water_mask']:.1f}%, цвет {data['water_metric']:.1f}%)"
        )

    if label in MOUNTAIN_LABELS or type_name in {"mountain", "natural_landmark"}:
        if has_mountain(frame):
            return True, None

        data = evidence(frame)

        return False, (
            "гора не подтверждена: нужны небо, горизонт и верхняя "
            f"текстура (небо {data['sky_metric']:.1f}%, "
            f"горизонт {data['horizon_ratio']:.2f}, "
            f"текстура {data['upper_texture']:.1f}%)"
        )

    if label in BUILDING_LABELS or type_name == "building_ruin":
        if has_structure(frame):
            return True, None

        return False, "маска строения/стены отсутствует или слишком мала"

    if label in ROAD_LABELS or type_name == "road_shape":
        if label in {"old stone path"} and not has_road(frame):
            return False, "каменная дорожка не подтверждена маской дороги/тропы"

        if has_road(frame):
            return True, None

        return False, "дорога/тропа не подтверждена маской или метриками покрытия"

    if label in CAR_LABELS or type_name == "transport":
        if has_car(frame):
            return True, None

        return False, "детекция транспорта не подтверждена маской автомобиля"

    if label in TREE_LABELS | GRASS_LABELS or type_name in {"flora", "phenology"}:
        if has_vegetation(frame):
            return True, None

        return False, "растительность не подтверждена маской дерева/травы"

    if label in SETTLEMENT_LABELS or type_name == "settlement_trace":
        if has_structure(frame) and has_road(frame):
            return True, None

        return False, (
            "поселение требует одновременно остатков строения и дороги "
            "в одном кадре"
        )

    if label in POLE_LABELS or type_name == "infrastructure":
        if source == "detector" and confidence >= 0.55:
            return True, None

        return False, (
            "опора/столб без структурной детекции — типовая текстура, "
            "не гео-улика"
        )

    return True, None


def canonical_entity(label: str) -> str:
    """Канонический ключ физической сущности для дедупликации."""

    value = str(label or "").strip().lower()

    if value in WATER_LABELS:
        return "water"

    if value in CAR_LABELS:
        return "car"

    if value in {"birch"}:
        return "birch"

    if value in {"conifers"}:
        return "conifers"

    if value in {"broadleaf trees"}:
        return "broadleaf"

    if value in GRASS_LABELS:
        return "grass"

    if value in {"path or track", "old stone path"}:
        return "path"

    if value in {
        "asphalt road or dirt road",
        "road embankment or cutting",
        "road junction or side road",
    }:
        return "road"

    if value in POLE_LABELS:
        return "utility_pole"

    if value in SETTLEMENT_LABELS:
        return "settlement"

    if value in BUILDING_LABELS:
        return "building_ruin"

    return value or "other"


def is_resolvable(clue: dict) -> bool:
    """Может ли улика быть «главной зацепкой», а не текстурой сцены.

    ТЗ 5.4: слабые типовые признаки (ЛЭП, столб ограды, «здание
    вообще», открытая земля) остаются текстурами. Главными считаются
    только резолвимые классы: вода, транспорт, флора/фенофаза,
    дорога/тропа, мост, конкретный ориентир, промышленный объект,
    знак и подтверждённые остатки строения.
    """

    label = str(clue.get("label") or "")
    type_name = str(clue.get("type") or "")

    if type_name in {"infrastructure", "settlement_trace", "terrain_trace"}:
        return label in {"asphalt road or dirt road", "path or track"}

    if type_name in {
        "water",
        "transport",
        "flora",
        "phenology",
        "bridge",
        "road",
        "path",
    }:
        return True

    if type_name in {
        "natural_landmark",
        "industrial",
        "signage",
        "estate",
        "church",
        "foundation",
        "architecture",
    }:
        return True

    if type_name == "building_ruin":
        return bool(clue.get("pixel_validated"))

    return label in {"river or stream", "car", "path or track"}


def strength(clue: dict) -> str:
    """Сила улики: сильная, средняя или текстурная."""

    if not is_resolvable(clue):
        return "texture"

    priority = str(clue.get("match_priority") or "low")

    return priority if priority in {"high", "medium"} else "medium"


__all__ = [
    "BUILDING_LABELS",
    "CAR_LABELS",
    "GRASS_LABELS",
    "POLE_LABELS",
    "ROAD_LABELS",
    "SETTLEMENT_LABELS",
    "TREE_LABELS",
    "WATER_LABELS",
    "canonical_entity",
    "evidence",
    "has_car",
    "has_road",
    "has_structure",
    "has_vegetation",
    "has_water",
    "is_resolvable",
    "strength",
    "validate_clue",
]
