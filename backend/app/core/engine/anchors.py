"""Аудит визуальных якорей и достижимая точность.

Движок гипотез умеет ранжировать версии места, но он молчит о другом:
почему версия места не может быть точкой. Пользователю нужен честный
ответ вида «по этим кадрам координаты не определить, потому что нет
читаемых табличек, уникальных зданий и номеров дорог». Для этого надо
различать три состояния, которые сейчас схлопнуты в одно «улики не
найдены»:

    found        — якорь есть и он достаточной силы;
    weak         — якорь есть, но непроверен или с низким весом;
    absent       — искали тем же обработчиком, в кадре ничего нет;
    not_searched — обработчик не запускался (нет стадии, нет сети,
                   модель упала): утверждать «якоря нет» нельзя.

Последнее различие критично: «километровых столбов не было в кадре» и
«детектор не работал, поэтому столбы не искали» — разные выводы, и
путать их нельзя.

Модуль — чистая функция над досье: ноль моделей, ноль сети,
детерминированный результат.
"""

from __future__ import annotations

from app.config import DEFAULT_REGION


# Порог, выше которого улика считается пригодным якорем. Ниже — это
# намёк, а не опора: его честно показываем как weak.
ANCHOR_WEIGHT_MIN = 0.45

# Классы якорей по убыванию силы. ``decisive`` в одиночку выводит
# вывод на уровень точки; ``supporting`` только сужают район.
#
# types — типы улик после TYPE_MAP; labels — подписи гео-улик
# детектора (dictionary.py), которые попадают в досье как
# scene_profile/vegetation, а не отдельным типом.
ANCHOR_CLASSES: tuple[dict, ...] = (
    {
        "id": "coordinates",
        "label": "GPS-точка или координаты в кадре",
        "strength": "decisive",
        "types": ("coordinates",),
        "ask": "EXIF/GPS-тег файла или координаты, произнесённые в речи",
    },
    {
        "id": "confirmed_toponym",
        "label": "читающаяся табличка со названием места",
        "strength": "decisive",
        "types": ("place_name", "sign_text"),
        "ask": "кадр крупным планом: стела, аншлаг населённого пункта",
    },
    {
        "id": "km_post",
        "label": "километровый столб с номером дороги",
        "strength": "decisive",
        "types": ("km_post", "km_post_match"),
        "ask": "столб крупно: номер дороги и километр",
    },
    {
        "id": "unique_building",
        "label": "уникальный ориентир: храм, водонапорка, труба",
        "strength": "decisive",
        "types": (),
        "labels": (
            "church",
            "tower",
            "water tower",
            "industrial chimney or tower",
            "monument",
            "lighthouse",
            "bridge abutment",
        ),
        "ask": "любой кадр с вертикальным уникальным силуэтом",
    },
    {
        "id": "road_number",
        "label": "номер дороги на знаке или схеме",
        "strength": "decisive",
        "types": ("transport",),
        "labels": ("road sign or post",),
        "text_required": True,
        "ask": "щиток с обозначением трассы (Р/105, 28Н-…)",
    },
    {
        "id": "marked_powerline",
        "label": "ЛЭП с маркировкой опор",
        "strength": "supporting",
        "types": (),
        "labels": ("metal utility pole", "utility pole"),
        "text_required": True,
        "ask": "опора с номером или табличкой",
    },
    {
        "id": "relief",
        "label": "характерный рельеф или гидрография",
        "strength": "supporting",
        "types": ("terrain", "water"),
        "labels": (
            "unique rock formation",
            "water body edge",
            "old stone path",
            "overgrown ditch",
        ),
        "ask": "панорама с перепадом высот или береговой линией",
    },
    {
        "id": "settlement_trace",
        "label": "следы бывшего поселения у дороги",
        "strength": "supporting",
        "types": ("historical_remnant",),
        "labels": (
            "remnants of foundation in grass",
            "ruined house or wall remains",
            "old wooden house with mezzanine",
            "boarded-up windows",
            "exposed brickwork",
            "collapsed fence post",
            "open ground with stones",
        ),
        "ask": "остов сруба, фундамент, погребной холм, валуны",
    },
    {
        "id": "road_shape",
        "label": "форма дороги: примыкание, насыпь, выемка",
        "strength": "supporting",
        "types": ("road_profile", "traffic_noise"),
        "labels": ("asphalt road or dirt road", "guardrail", "culvert"),
        "ask": "общий план дороги в обе стороны и вид перекрёстка",
    },
    {
        "id": "panorama",
        "label": "панорама с узнаваемой линией горизонта",
        "strength": "supporting",
        "types": (),
        "labels": ("distinctive tree group", "isolated tall tree with bent trunk"),
        "ask": "20–30 секунд видео с поворотом камеры",
    },
)

# Уровни достижимой точности. Формулировки — это то, что сервис
# обязан честно сказать пользователю вместо чисел «95%».
PRECISION_LEVELS = {
    "L0": {
        "label": "только очень широкий класс мест",
        "note": (
            "без карт и дополнительных данных можно назвать лишь класс "
            "локаций, а не район и не точку"
        ),
    },
    "L1": {
        "label": "тип места и вероятные районы",
        "note": (
            "по профилю местности и следам поселения можно назвать класс "
            "кандидатов и приоритетные районы"
        ),
    },
    "L2": {
        "label": "несколько точек-кандидатов",
        "note": (
            "улики сужают область до перечисляемых кандидатов; нужна "
            "сверка по спутнику и исторической карте"
        ),
    },
    "L3": {
        "label": "конкретная точка",
        "note": (
            "есть прямая привязка: GPS, подтверждённый топоним или "
            "км-столб, сопоставленный с дорогой"
        ),
    },
}

# Порядок проверки уровней: от самого сильного основания.
_DECISIVE = tuple(
    item["id"] for item in ANCHOR_CLASSES if item["strength"] == "decisive"
)
_SUPPORTING = tuple(
    item["id"] for item in ANCHOR_CLASSES if item["strength"] == "supporting"
)


def _number(value, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default

    return result if result == result else default


def _evidence_types(evidence: list[dict]) -> dict[str, list[dict]]:
    """Тип улики → список улик этого типа."""

    by_type: dict[str, list[dict]] = {}

    for item in evidence or []:
        if not isinstance(item, dict):
            continue

        by_type.setdefault(str(item.get("type") or ""), []).append(item)

    return by_type


def _scene_labels(dossier: dict) -> dict[str, dict]:
    """Подписи гео-улик детектора: label → вес.

    Уверенность берётся из ``max_confidence`` (в сводке нет поля
    ``confidence``). Повторность по кадрам слегка повышает вес: одна и
    та же опора в пяти кадрах надёжнее одиночного срабатывания, но
    потолок один — дублирование кадров не превращает слабую улику
    в решающую.
    """

    found: dict[str, dict] = {}

    for item in dossier.get("unique_geo_clues") or []:
        if not isinstance(item, dict):
            continue

        label = str(item.get("label") or "").strip().casefold()

        if not label:
            continue

        confidence = _number(
            item.get("max_confidence") or item.get("confidence"),
            0.3,
        )
        frames = int(_number(item.get("frame_count"), 1.0))
        repeat_bonus = 0.04 * min(max(frames - 1, 0), 4)
        weight = min(0.75, confidence + repeat_bonus)

        if label not in found or weight > found[label]["weight"]:
            found[label] = {
                "label": label,
                "label_ru": item.get("label_ru") or label,
                "weight": weight,
                "frames": frames,
            }

    return found


def _stage_state(stages: dict | None, name: str) -> str:
    stage = (stages or {}).get(name) or {}

    return str(stage.get("status") or "missing")


def _searched(anchor: dict, evidence: list[dict], dossier: dict,
              stages: dict | None) -> bool:
    """Искался ли этот класс якорей вообще.

    Без успешного визуального анализа не искали ни детектор, ни OCR;
    без речи — не искали произнесённые топонимы. В этом статусе
    «не найдено» означает «не смотрели», и писать об этом нельзя.
    """

    stages = stages or {}
    types = set(anchor.get("types") or ())
    labels = set(anchor.get("labels") or ())
    visual = _stage_state(stages, "visual_analysis") == "completed"
    speech = _stage_state(stages, "speech") == "completed"

    if types & {"coordinates"}:
        return True

    if types & {"place_name", "sign_text"}:
        # Топоним ищется и в OCR, и в речи: достаточно одного живого канала.
        return visual or speech

    if types & {"transport"}:
        return visual or speech

    if types & {"km_post", "km_post_match"}:
        return visual

    if labels and not visual:
        return False

    if types & {"terrain", "water"}:
        return visual

    if types & {"historical_remnant", "road_profile", "traffic_noise"}:
        return visual or _stage_state(
            stages, "place_profile"
        ) == "completed"

    if labels:
        return visual

    return bool(dossier.get("evidence_counts"))


def _has_text(by_type: dict, dossier: dict) -> bool:
    """Есть ли текстовые улики, прочитанные с объектов (OCR/речь)."""

    text_types = {
        "sign_text", "place_name", "brand", "transport",
        "contact", "units", "text", "repetition",
    }

    if any(t in by_type for t in text_types):
        return True

    return bool(dossier.get("evidence_counts", {}).get("text"))


def _status(anchor: dict, by_type: dict, labels: dict, searched: bool,
            has_text: bool = True) -> dict:
    """found / weak / absent / not_searched для одного класса."""

    if not searched:
        return {
            "status": "not_searched",
            "weight": 0.0,
            "detail": "обработчик не запускался — утверждать об отсутствии нельзя",
        }

    best = 0.0
    detail = ""
    validation = None

    for type_name in anchor.get("types") or ():
        for item in by_type.get(type_name) or []:
            weight = _number(item.get("weight"), 0.3)
            details = item.get("details") or {}
            validation = details.get("validation") or validation

            if weight > best:
                best = weight
                detail = str(item.get("observed") or "")[:160]

    for label in anchor.get("labels") or ():
        hit = labels.get(label.casefold())

        if hit and hit["weight"] > best:
            best = hit["weight"]
            detail = hit["label_ru"]

    if best <= 0.0:
        return {"status": "absent", "weight": 0.0, "detail": ""}

    # Непроверенный топоним — это намёк, а не опора: иначе непроверенная
    # строка из речи поднимает вывод до уровня точки.
    if anchor["id"] == "confirmed_toponym" and validation != "confirmed":
        return {
            "status": "weak",
            "weight": round(best, 3),
            "detail": detail,
            "reason": "топоним не подтверждён справочником",
        }

    # Класс требует прочитанного текста: найденный объект (стойка знака,
    # опора) ещё не означает, что прочитан номер дороги или маркировка.
    # Без OCR это «объект есть, данные не сняты», а не якорь.
    if anchor.get("text_required") and not has_text:
        return {
            "status": "weak",
            "weight": round(best, 3),
            "detail": detail,
            "reason": "объект найден, но текст с него не прочитан",
        }

    if best < ANCHOR_WEIGHT_MIN:
        return {
            "status": "weak",
            "weight": round(best, 3),
            "detail": detail,
            "reason": "низкая уверенность распознавания",
        }

    return {"status": "found", "weight": round(best, 3), "detail": detail}


def audit(evidence: list[dict], dossier: dict | None = None,
          stages: dict | None = None) -> dict:
    """Посчитать якоря и уровень достижимой точности.

    Возвращает список классов с статусами, сводку и вердикт:
    что можно утверждать по этому набору кадров.
    """

    dossier = dossier or {}
    by_type = _evidence_types(evidence)
    labels = _scene_labels(dossier)
    has_text = _has_text(by_type, dossier)

    anchors = []

    for anchor in ANCHOR_CLASSES:
        searched = _searched(anchor, evidence, dossier, stages)
        state = _status(anchor, by_type, labels, searched, has_text)
        anchors.append({
            "id": anchor["id"],
            "label": anchor["label"],
            "strength": anchor["strength"],
            "ask": anchor["ask"],
            **state,
        })

    found = [a for a in anchors if a["status"] == "found"]
    weak = [a for a in anchors if a["status"] == "weak"]
    absent = [a for a in anchors if a["status"] == "absent"]
    not_searched = [a for a in anchors if a["status"] == "not_searched"]

    decisive = [a for a in found if a["strength"] == "decisive"]
    supporting = [a for a in found if a["strength"] == "supporting"]
    supporting_weak = [a for a in weak if a["strength"] == "supporting"]

    level = _level(decisive, supporting, supporting_weak, absent, weak)

    return {
        "anchors": anchors,
        "found": [a["id"] for a in found],
        "weak": [a["id"] for a in weak],
        "absent": [a["id"] for a in absent],
        "not_searched": [a["id"] for a in not_searched],
        "decisive": [a["id"] for a in decisive],
        "supporting": [a["id"] for a in supporting],
        "anchor_count": len(found),
        "precision": level,
        "precision_label": PRECISION_LEVELS[level]["label"],
        "precision_note": PRECISION_LEVELS[level]["note"],
        "verdict": _verdict(decisive, supporting, supporting_weak, absent,
                            not_searched, weak),
        "next_best_input": _next_best(not_searched, weak, absent),
    }


def _level(decisive: list, supporting: list, supporting_weak: list,
           absent: list, weak: list) -> str:
    """L3 точка, L2 кандидаты, L1 класс места, L0 только класс мест широко."""

    if decisive:
        return "L3"

    # Есть хотя бы один подтверждённый поддерживающий якорь — уже можно
    # перечислять кандидатов, а не только описывать тип местности.
    if len(supporting) >= 2:
        return "L2"

    if supporting or supporting_weak or weak:
        return "L1"

    if absent:
        return "L0"

    return "L0"


def _verdict(decisive: list, supporting: list, supporting_weak: list,
             absent: list, not_searched: list, weak: list) -> str:
    """Главный честный абзац ответа: можно или нельзя дать координату."""

    if decisive:
        names = ", ".join(a["label"].lower() for a in decisive[:3])

        return (
            f"Координату можно выводить как точку: есть решающая улика — "
            f"{names}. Остальные классы якорей её только подтверждают."
        )

    if supporting or supporting_weak or weak:
        have = ", ".join(
            a["label"].lower()
            for a in [*supporting, *supporting_weak, *weak][:4]
        )
        missing = ", ".join(a["label"].lower() for a in absent[:5])
        parts = [
            "По этим кадрам точно определить координаты нельзя — "
            "визуальных якорей почти нет."
        ]

        if have:
            parts.append(f"Есть только косвенные признаки: {have}.")

        if missing:
            parts.append(f"Нет {missing}.")

        if not_searched:
            parts.append(
                "Часть классов не проверялась ("
                + ", ".join(a["id"] for a in not_searched[:4])
                + "): соответствующие обработчики не запускались, поэтому "
                "об их отсутствии говорить нельзя."
            )

        parts.append(
            "Разумное сужение круга и методику поиска дать можно."
        )

        return " ".join(parts)

    if not_searched:
        names = ", ".join(a["id"] for a in not_searched[:5])

        return (
            "По этим кадрам координаты не определить: визуальные якоря "
            f"не проверялись ({names}). Об их отсутствии говорить нельзя — "
            "соответствующие обработчики не запускались. Сначала нужен "
            "прогон анализа кадров."
        )

    return (
        "По этим кадрам координаты не определить и сузить круг нельзя: "
        "не найдено ни одного якоря, годного хотя бы для класса места."
    )


def _next_best(not_searched: list, weak: list, absent: list) -> list[dict]:
    """Что дослать, чтобы вывод стал сильнее, в порядке полезности.

    Сначала — классы, которые вообще не проверялись: это дёшево и
    снимает неопределённость. Затем слабые: их достаточно усилить
    одним кадром. Полностью отсутствующие идут последними — их может
    просто не быть в этой местности.
    """

    result = []

    for group, reason in (
        (not_searched, "класс якорей ещё не проверялся"),
        (weak, "проверен, но с низкой уверенностью"),
        (absent, "в кадрах не найден"),
    ):
        for anchor in group:
            result.append({
                "anchor": anchor["id"],
                "label": anchor["label"],
                "ask": anchor["ask"],
                "why": reason,
                "strength": anchor["strength"],
            })

    # Решающие классы всегда важнее поддерживающих.
    result.sort(key=lambda item: (
        0 if item["strength"] == "decisive" else 1,
        0 if item["why"].startswith("класс якорей ещё") else
        1 if item["why"].startswith("проверен") else 2,
    ))

    return result[:8]


def band_is_honest(result: dict, region=None) -> dict:
    """Проверка, что заявленное сужение полосы не фиктивное.

    Сужением нельзя называть область, которая покрывает весь априор
    региона: полоса 56.0–58.6° при априоре 56.0–58.6° — это не сужение.
    """

    band = (result or {}).get("band") or {}
    region = list(region or DEFAULT_REGION)

    if not band.get("narrowed"):
        return {"honest": True, "reason": None}

    funnel = (result or {}).get("funnel") or {}
    prior = _number(funnel.get("prior_band_width_km"), 0.0)
    width = _number(funnel.get("band_width_km"), 0.0)

    if prior <= 0 or width <= 0:
        return {"honest": True, "reason": None}

    if width >= prior * 0.98:
        return {
            "honest": False,
            "reason": (
                f"полоса {width:.0f} км не уже априора {prior:.0f} км — "
                "сужения нет"
            ),
        }

    return {"honest": True, "reason": None}


__all__ = [
    "ANCHOR_CLASSES",
    "ANCHOR_WEIGHT_MIN",
    "PRECISION_LEVELS",
    "audit",
    "band_is_honest",
]
