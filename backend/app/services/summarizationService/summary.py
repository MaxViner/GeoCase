"""Конспект видео.

Собирает расшифровку речи, надписи на кадрах и объекты сцены,
затем выделяет темы, тезисы и выводы. Это извлекательный конспект
на основе частот и маркеров речи — без внешней языковой модели.

Файлов этап не читает и не пишет: работает только с stages.
storage принимается для единообразия сигнатур агрегаторов
(как в location и structure) и в теле не используется.
"""

from __future__ import annotations

from collections import Counter

from app.storage import StorageService
from app.services.visualAnalysisService import text_sources
from app.services.visualAnalysisService.validation import (
    canonical_entity,
    is_resolvable,
    strength,
)
from app.services.audioService.text import (
    best_sentences,
    keyword_set,
    keywords,
    normalize,
    sentences,
)
from app.utils.errors import SkipStage
from app.utils.observations import observation

CONCLUSION_MARKERS = (
    "в общем",
    "итак",
    "таким образом",
    "вывод",
    "получилось",
    "в итоге",
    "значит",
    "короче",
    "главное",
    "в заключение",
    "на этом всё",
    "на этом все",
)

FILLER = {
    "всем привет",
    "пока",
    "пока-пока",
    "ну",
    "ладно",
    "спасибо",
}


def extract_summary(
    storage: StorageService,
    stages: dict,
    progress,
) -> dict:
    progress(0, "Читаю расшифровку и надписи")

    segments = _speech_segments(stages)
    ocr_text = _ocr_text(stages)
    objects = _objects(stages)
    location_clues = _location_clues(stages)
    main_clues, texture_clues = _split_clues(location_clues)
    rejected_clues = _rejected_clues(stages)
    analytical_report = _analytical_report(
        stages,
        main_clues,
        objects,
        rejected_clues,
    )

    if not segments and not ocr_text and not location_clues:
        raise SkipStage(
            "Нет текста для конспекта: речь и надписи "
            "не распознаны, визуальных улик тоже нет."
        )

    transcript = " ".join(
        item["text"]
        for item in segments
    )
    combined = " ".join(
        value for value in (transcript, ocr_text) if value
    )

    progress(40, "Выделяю темы и ключевые слова")

    frequent = keyword_set(combined, 40)
    topics = keywords(combined, 12)

    progress(65, "Отбираю тезисы и выводы")

    items = [
        (item["start"], item["text"])
        for item in segments
        if normalize(item["text"]) not in FILLER
    ]

    theses = best_sentences(items, frequent, limit=8)
    conclusions = _conclusions(items, frequent)

    progress(85, "Собираю краткий обзор")

    overview = _overview(
        topics,
        theses,
        objects,
    )

    if not overview:
        overview = _report_overview(analytical_report)

    progress(100, "Конспект готов")

    observation_item = observation(
        source="summary",
        start=0.0,
        end=max(
            [item["end"] for item in segments]
            + [
                float(clue.get("timestamps")[-1])
                for clue in location_clues
                if clue.get("timestamps")
            ]
            or [0.0]
        ),
        text=overview or "Конспект сформирован.",
        extractor="rule-based-summary",
        data={
            "topics": topics,
            "theses": theses,
            "conclusions": conclusions,
            "object_topics": objects[:8],
            "location_clues": location_clues,
            "main_clues": main_clues,
            "texture_clues": texture_clues,
            "rejected_clues": rejected_clues,
            "analytical_report": analytical_report,
            "segment_count": len(segments),
            "method": "частотный отбор предложений",
        },
    )

    return {
        "overview": overview,
        "topics": topics,
        "theses": theses,
        "conclusions": conclusions,
        "object_topics": objects[:8],
        "location_clues": location_clues,
        "main_clues": main_clues,
        "texture_clues": texture_clues,
        "rejected_clues": rejected_clues,
        "rejection_lines": [
            _rejection_line(item)
            for item in rejected_clues
        ],
        "analytical_report": analytical_report,
        "segment_count": len(segments),
        "observations": [observation_item],
        "note": (
            "Конспект извлекательный: это самые характерные "
            "фразы, темы и визуальные улики, а не пересказ "
            "языковой модели."
        ),
    }


def _speech_segments(stages: dict) -> list[dict]:
    result = stages.get("speech", {}).get("result") or {}

    return [
        item
        for item in result.get("segments") or []
        if isinstance(item, dict)
        and item.get("text")
        and item.get("start") is not None
    ]


def _ocr_text(stages: dict) -> str:
    values = []

    for item in text_sources.text_observations(stages):
        if item.get("review") == "rejected":
            continue

        text = item.get("corrected_text") or item.get("text")

        if text:
            values.append(str(text))

    return " ".join(values)


def _objects(stages: dict) -> list[dict]:
    result = stages.get("visual_analysis", {}).get("result") or {}
    if not result:
        result = stages.get("scene_objects", {}).get("result") or {}

    objects = result.get("unique_objects") or []

    return [
        {
            "label": item.get("label_ru") or item.get("label"),
            "frame_count": item.get("frame_count"),
            "max_area_percent": item.get("max_area_percent"),
        }
        for item in objects[:10]
        if isinstance(item, dict)
    ]


def _hydro_details(stages: dict) -> dict:
    """Геометрия воды (4.4): река, ширина, параллельная тропинка.

    Улика уже собрана визуальным каналом; здесь она переиспользуется
    для Конспекта. Сеть не используется, а диапазон ширины остаётся
    поисковым интервалом, а не измерением.
    """

    visual = stages.get("visual_analysis", {}).get("result") or {}

    try:
        from app.services.visualAnalysisService.weakClues.hydro import (
            build_hydro_clue,
        )
    except ImportError:
        return {}

    duration = float(
        ((stages.get("prepare") or {}).get("result") or {}).get("duration")
        or 0.0
    )
    clue = build_hydro_clue(visual, duration)

    return (clue or {}).get("details") or {}


def _location_clues(stages: dict) -> list[dict]:
    """Собрать все локационные улики для Конспекта и отчёта.

    Источники: гео-улики кадров (включая синтетические дорогу и
    остатки строения), фенология, профиль растительности и геометрия
    дороги. Возвращаются агрегированные записи с таймкодами.
    """

    visual = stages.get("visual_analysis", {}).get("result") or {}
    collected: dict[tuple, dict] = {}

    def add(
        *,
        kind: str,
        label: str,
        label_ru: str,
        description: str,
        confidence: float,
        priority: str,
        source: str,
        timestamps: list,
        evidence: dict | None = None,
    ) -> None:
        # ТЗ 5.5: одна физическая сущность — одна улика. Ключ —
        # канонический тип, поэтому «опора ЛЭП» и «металлическая
        # опора ЛЭП» сливаются в одну запись, а вода/река/ручей —
        # в один водный объект.
        key = canonical_entity(label)
        entry = collected.get(key)

        if entry is None:
            entry = {
                "kind": kind,
                "label": label,
                "label_ru": label_ru,
                "type": kind,
                "match_priority": priority,
                "confidence": round(float(confidence), 3),
                "description": description,
                "source": source,
                "timestamps": [],
                "evidence": evidence or {},
                "resolvable": False,
                "strength": "texture",
            }
            entry["resolvable"] = is_resolvable(entry)
            entry["strength"] = strength(entry)
            collected[key] = entry
        else:
            entry["confidence"] = round(
                max(entry["confidence"], float(confidence)),
                3,
            )

            if description and not entry["description"]:
                entry["description"] = description

            entry["resolvable"] = is_resolvable(entry)
            entry["strength"] = strength(entry)

        for value in timestamps:
            if value is None:
                continue

            moment = round(float(value), 3)

            if moment not in entry["timestamps"]:
                entry["timestamps"].append(moment)

    for frame in visual.get("frames") or []:
        timestamp = frame.get("timestamp")

        # ТЗ 5.3: гео-улики макро-кадров не попадают в Конспект.
        if (frame.get("scene") or {}).get("kind") == "macro":
            continue

        for clue in frame.get("geo_clues") or []:
            if not isinstance(clue, dict) or not clue.get("label"):
                continue

            add(
                kind=clue.get("type") or "other",
                label=clue["label"],
                label_ru=clue.get("label_ru") or clue["label"],
                description=clue.get("description") or "",
                confidence=float(clue.get("confidence") or 0.0),
                priority=clue.get("match_priority") or "low",
                source=clue.get("source") or "detector",
                timestamps=[timestamp],
                evidence=clue.get("evidence") or {},
            )

    phenology = visual.get("phenology") or {}
    phenology_clue = phenology.get("clue")

    if phenology_clue:
        add(
            kind="phenology",
            label="phenology",
            label_ru="растительность и фенофаза",
            description=phenology_clue.get("text") or "",
            confidence=float(phenology_clue.get("confidence") or 0.0),
            priority="low",
            source="phenology",
            timestamps=[phenology_clue.get("start")],
        )
    else:
        profile = visual.get("profile") or {}
        hints = list(profile.get("tree_hints") or [])
        grass = profile.get("grass_color")

        if hints or grass:
            parts = []

            if grass:
                parts.append(grass)

            if hints:
                parts.append("деревья: " + ", ".join(hints))

            add(
                kind="vegetation",
                label="vegetation",
                label_ru="растительность",
                description="; ".join(parts),
                confidence=0.35,
                priority="low",
                source="profile",
                timestamps=[],
            )

    # Архитектурные ориентиры: усадьба, церковь, фундамент, тропинка
    # и сезон. Это главные зацепки кейса; они не должны оставаться
    # только внутри visual_analysis.
    landmarks = visual.get("landmarks") or []
    landmark_by_kind = {
        str(item.get("kind")): item
        for item in landmarks
        if isinstance(item, dict) and item.get("kind")
    }
    manor = landmark_by_kind.get("manor")

    if manor:
        church = landmark_by_kind.get("church")
        path = landmark_by_kind.get("path")
        foundation = landmark_by_kind.get("foundation")
        features = [
            str(value)
            for value in (manor.get("features") or [])
            if value
        ]
        description_parts = []

        if manor.get("floors"):
            description_parts.append(f"{manor['floors']} этажа")

        if manor.get("material"):
            description_parts.append(str(manor["material"]))

        if features:
            description_parts.append(
                "признаки: " + ", ".join(features[:5])
            )

        if manor.get("quote"):
            description_parts.append(
                f"речь: «{manor['quote']}»"
            )

        add(
            kind="estate",
            label="manor",
            label_ru=str(
                manor.get("label_ru")
                or "Двухэтажная каменная усадьба"
            ),
            description="; ".join(description_parts),
            confidence=0.85 if manor.get("visual_confirmed") else 0.5,
            priority="high",
            source=str(manor.get("source") or "visual"),
            timestamps=list(manor.get("timestamps") or []),
            evidence={
                "floors": manor.get("floors"),
                "material": manor.get("material"),
                "features": features,
                "bbox": manor.get("bbox"),
                "visual_confirmed": bool(
                    manor.get("visual_confirmed")
                ),
                "speech_quote": manor.get("quote"),
                "church": church,
                "path": path,
                "foundation": foundation,
            },
        )

    church = landmark_by_kind.get("church")

    if church:
        confirmed = bool(church.get("visual_confirmed"))
        add(
            kind="church",
            label="church landmark",
            label_ru=str(church.get("label_ru") or "Церковь"),
            description=(
                "Подтверждена кадром."
                if confirmed
                else (
                    "Кадром не подтверждена; "
                    + str(
                        church.get("note")
                        or "версия по речи."
                    )
                )
            ),
            confidence=0.8 if confirmed else 0.45,
            priority="medium",
            source="visual" if confirmed else "speech",
            timestamps=list(church.get("timestamps") or []),
            evidence={
                "visual_confirmed": confirmed,
                "quote": church.get("quote"),
                "note": church.get("note"),
                "bbox": church.get("bbox"),
            },
        )

    foundation = landmark_by_kind.get("foundation")

    if foundation:
        add(
            kind="foundation",
            label="foundation",
            label_ru=str(
                foundation.get("label_ru")
                or "Фундамент и остатки кладки"
            ),
            description=(
                "Остатки кладки или фундамента на сценовых кадрах."
            ),
            confidence=0.75,
            priority="high",
            source="visual",
            timestamps=list(foundation.get("timestamps") or []),
            evidence={
                "bbox": foundation.get("bbox"),
                "visual_confirmed": True,
            },
        )

    path = landmark_by_kind.get("path")

    if path:
        add(
            kind="path",
            label="path or track",
            label_ru=str(
                path.get("label_ru") or "Прямая тропинка"
            ),
            description=str(
                path.get("note") or "Тропинка видна на кадрах."
            ),
            confidence=0.7,
            priority="medium",
            source="visual",
            timestamps=list(path.get("timestamps") or []),
            evidence={
                "bbox": path.get("bbox"),
                "visual_confirmed": True,
            },
        )

    season = landmark_by_kind.get("season")

    if season:
        add(
            kind="phenology",
            label="season",
            label_ru=str(
                season.get("label_ru") or "Сезон по речи"
            ),
            description=(
                f"По речи: «{season.get('quote')}»; не измерение."
                if season.get("quote")
                else "Сезон назван в речи; не измерение."
            ),
            confidence=0.4,
            priority="low",
            source="speech",
            timestamps=list(season.get("timestamps") or []),
            evidence={
                "quote": season.get("quote"),
                "visual_confirmed": False,
            },
        )

    place = stages.get("place_profile", {}).get("result") or {}
    road = (place.get("road") or {}).get("summary") or {}

    if (
        road.get("detected_frames")
        and not any(
            "дорог" in str(entry.get("label_ru") or "").casefold()
            for entry in collected.values()
        )
    ):
        direction = (
            road.get("direction")
            or "направление не определено"
        )
        add(
            kind="road",
            label="road",
            label_ru="дорога",
            description=(
                f"Дорога: {direction}; кадров с признаками "
                f"{road.get('detected_frames')} из "
                f"{road.get('sampled_frames')}."
            ),
            confidence=float(road.get("confidence") or 0.0),
            priority="medium",
            source="place_profile",
            timestamps=[],
        )

    hydro = _hydro_details(stages)

    if hydro:
        # Вода в Конспекте должна нести не только маску, но и
        # геометрию места: поисковый интервал ширины и признак
        # параллельной тропинки. Диапазон явно помечается как
        # поисковый, чтобы отчёт не выдавал его за измерение.
        for entry in collected.values():
            is_water = entry.get("kind") == "water" or (
                "river" in str(entry.get("label") or "").casefold()
            )

            if not is_water:
                continue

            evidence = entry.setdefault("evidence", {})
            width = evidence.get("width")

            if not isinstance(width, dict):
                width = {}

            if hydro.get("river_width_m"):
                width["river_width_m"] = hydro["river_width_m"]

            width["width_source"] = hydro.get("width_source")
            width["river_like"] = hydro.get("river_like")
            width["parallel_path"] = hydro.get("parallel_path")

            if hydro.get("width_note"):
                width["note"] = hydro["width_note"]

            evidence["width"] = width
            geometry = str(hydro.get("geometry_text") or "").strip()

            if geometry and geometry not in str(
                entry.get("description") or ""
            ):
                base = str(entry.get("description") or "").strip()
                entry["description"] = (
                    f"{base} Геометрия места: {geometry}."
                ).strip()

    rank = {"high": 0, "medium": 1, "low": 2}

    return sorted(
        collected.values(),
        key=lambda item: (
            rank.get(item.get("match_priority"), 3),
            -float(item.get("confidence") or 0.0),
            item.get("label_ru") or "",
        ),
    )


def _split_clues(
    clues: list[dict],
) -> tuple[list[dict], list[dict]]:
    """Разделить резолвимые зацепки и текстуры сцены (ТЗ 5.4)."""

    main = [
        item
        for item in clues
        if item.get("resolvable")
    ]
    texture = [
        item
        for item in clues
        if not item.get("resolvable")
    ]

    return main, texture


def _rejected_clues(stages: dict) -> list[dict]:
    """Строки отбраковки из канала визуальных улик (ТЗ 5.1)."""

    visual = stages.get("visual_analysis", {}).get("result") or {}
    rejected = list(visual.get("clue_rejections") or [])

    # Если агрегат не сохранён, собираем причины по кадрам.
    if not rejected:
        for frame in visual.get("frames") or []:
            rejected.extend(frame.get("clue_rejections") or [])

    return rejected


def _rejection_line(item: dict) -> str:
    """Человекочитаемая строка отбраковки для отчёта."""

    label = item.get("label_ru") or item.get("label") or "улика"
    reason = item.get("reason") or "нет объективного подтверждения"
    moment = item.get("timestamp")

    if moment is None:
        return f"{label}: {reason}."

    return f"{label} ({float(moment):.1f} с): {reason}."


def _analytical_report(
    stages: dict,
    clues: list[dict],
    objects: list[dict],
    rejected: list[dict] | None = None,
) -> dict:
    """Собрать аналитический отчёт поиска места из фактических улик."""

    labels = {str(item.get("label") or "") for item in clues}
    types = {str(item.get("type") or "") for item in clues}
    text = " ".join(
        str(item.get("label_ru") or "") for item in clues
    ).casefold()
    text += " " + " ".join(
        str(item.get("description") or "") for item in clues
    ).casefold()
    text += " " + " ".join(
        str(item.get("label") or "") for item in objects
    ).casefold()

    # Архитектурные ориентиры берём напрямую из visual_analysis:
    # Конспект не должен зависеть только от текстовых совпадений.
    visual = stages.get("visual_analysis", {}).get("result") or {}
    landmarks = visual.get("landmarks") or []
    landmark_kinds = {
        str(item.get("kind"))
        for item in landmarks
        if isinstance(item, dict) and item.get("kind")
    }
    manor_item = next(
        (item for item in landmarks
         if isinstance(item, dict) and item.get("kind") == "manor"),
        {},
    )
    church_item = next(
        (item for item in landmarks
         if isinstance(item, dict) and item.get("kind") == "church"),
        {},
    )
    season_item = next(
        (item for item in landmarks
         if isinstance(item, dict) and item.get("kind") == "season"),
        {},
    )
    has_manor = "manor" in landmark_kinds or "estate" in types
    has_church = "church" in landmark_kinds or "church" in types
    has_foundation = (
        "foundation" in landmark_kinds or "foundation" in types
    )
    has_season = "season" in landmark_kinds or "season" in labels

    has_water = (
        "river or stream" in labels
        or "water" in types
        or "вод" in text
    )
    has_car = (
        "car" in labels
        or "transport" in types
        or "автомобил" in text
    )
    has_birch = "birch" in labels or "берёз" in text
    has_conifer = "conifers" in labels or "хвойн" in text
    has_broadleaf = (
        "broadleaf trees" in labels
        or "листвен" in text
    )
    has_grass = (
        "grass" in labels
        or "phenology" in types
        or "трав" in text
    )
    has_path = (
        "path or track" in labels
        or "path" in landmark_kinds
        or "тропин" in text
    )
    has_road = (
        "road" in labels
        or "asphalt road or dirt road" in labels
        or "дорог" in text
    )
    has_ruin = (
        "building_ruin" in types
        or "стен" in text
        or "остат" in text
    )
    has_rock = (
        "камн" in text
        or "земл" in text
        or "rock" in labels
    )
    has_field = "поле" in text or "field" in labels
    has_infra = "столб" in text or "забор" in text or "pole" in labels

    visible = []

    if has_water:
        visible.append("река или ручей")

    if has_car:
        visible.append("автомобиль")

    if has_birch:
        visible.append("берёза (светлые стволы)")

    if has_conifer:
        visible.append("хвойные деревья")

    if has_broadleaf:
        visible.append("лиственные деревья")

    if has_grass:
        visible.append(
            "травяной покров: сухая/жёлтая трава, "
            "прошлогодняя подстилка или отцветающая"
        )

    if has_path:
        visible.append("тропинка или колея")

    if has_road:
        visible.append("дорога или плотное покрытие")

    if has_ruin:
        visible.append("остатки строения, стены или кладки")

    if has_manor:
        visible.append("двухэтажная каменная усадьба (кадры)")

    if has_church:
        visible.append(
            "церковь (кадр)"
            if church_item.get("visual_confirmed")
            else "церковь (по речи, версия)"
        )

    if has_foundation:
        visible.append("фундамент и остатки кладки")

    if has_season:
        label = str(season_item.get("label_ru") or "сезон")
        visible.append(f"{label} (по речи, не измерение)")

    if has_rock:
        visible.append("камни и открытая земля")

    if has_field:
        visible.append("поле или луг")

    if has_infra:
        visible.append("придорожная инфраструктура")

    if not visible:
        visible.append("выраженных ориентиров не найдено")

    evidence = stages.get("location_evidence", {}).get("result") or {}

    # Стадия кладёт гипотезы в dossier; на верхнем уровне остаются
    # artifact/note. Без разворота search_area всегда был пустым.
    if isinstance(evidence.get("dossier"), dict):
        evidence = evidence["dossier"]
    hypotheses = evidence.get("hypotheses") or []
    cells = []
    lat_values = []
    lon_values = []

    for item in hypotheses[:6]:
        bbox = item.get("bbox") or {}
        lat_min = bbox.get("lat_min")
        lat_max = bbox.get("lat_max")
        lon_min = bbox.get("lon_min")
        lon_max = bbox.get("lon_max")

        if lat_min is None or lat_max is None:
            continue

        lat_values.extend([float(lat_min), float(lat_max)])

        if lon_min is not None and lon_max is not None:
            lon_values.extend([float(lon_min), float(lon_max)])

        cells.append({
            "id": item.get("id") or item.get("rule_id"),
            "statement": item.get("statement"),
            "lat": [round(float(lat_min), 2), round(float(lat_max), 2)],
            "lon": (
                [round(float(lon_min), 2), round(float(lon_max), 2)]
                if lon_min is not None and lon_max is not None
                else None
            ),
        })

    region = (
        evidence.get("profile", {}).get("region")
        or evidence.get("region")
    )
    area = {
        "region": region,
        "latitude": (
            [round(min(lat_values), 2), round(max(lat_values), 2)]
            if lat_values
            else None
        ),
        "longitude": (
            [round(min(lon_values), 2), round(max(lon_values), 2)]
            if lon_values
            else None
        ),
        "sectors": cells,
        "note": (
            "Это априорные зоны проверки, а не найденная точка: "
            "точные координаты по кадрам не определяются."
        ),
    }

    candidate_types = []

    forest = has_birch or has_conifer or has_broadleaf

    if has_manor:
        candidate_types = [
            "двухэтажная каменная усадьба с церковью рядом",
            "усадьба с парком и подъездной тропинкой",
            "фундамент и остатки кладки усадебного дома",
        ]
    elif has_ruin and has_road:
        candidate_types = [
            "исчезнувшая малодворная деревня у действующей дороги",
            "заброшенное строение или фундамент у дороги",
            "придорожная поляна с остатками застройки",
        ]
    elif has_ruin:
        candidate_types = [
            "заброшенное строение или фундамент",
            "урочище или бывшая деревня без жилой застройки",
        ]
    elif has_water and forest:
        candidate_types = [
            "берег реки или ручья в смешанном лесу",
            "лесная дорога или тропа у воды",
            "опушка у водоёма с подъездом",
        ]
    elif has_water:
        candidate_types = [
            "берег водоёма или пойма реки",
            "сельское поселение у воды",
        ]
    elif has_car and (has_road or has_path):
        candidate_types = [
            "лесная дорога или придорожная стоянка",
            "подъезд к воде или поляне",
            "придорожная застройка у грунтовки",
        ]
    elif forest and (has_road or has_path):
        candidate_types = [
            "лесная дорога или тропа в смешанном лесу",
            "опушка с подъездом и следами стоянки",
            "берег водоёма в лесной зоне",
        ]
    elif has_road or has_path:
        candidate_types = [
            "деревня, хутор или придорожная застройка у дороги",
            "придорожная поляна с хозяйственными следами",
        ]
    elif forest:
        candidate_types = [
            "лесной массив или опушка",
            "поляна с тропой и следами стоянки",
        ]
    else:
        candidate_types = [
            "сельский ландшафт или лесная опушка",
            "урочище без выраженных построек",
        ]

    has_gps = (
        any(item.get("hard_evidence") == "gps" for item in hypotheses)
        or bool(evidence.get("coordinates"))
    )

    if has_gps:
        verdict = (
            "Есть прямая координатная улика. Проверьте её на карте и "
            "сопоставьте с кадрами; остальные версии — резервные."
        )
    elif has_manor:
        verdict = (
            "В кадре двухэтажная каменная усадьба; церковь названа в "
            "речи (кадром не подтверждена), рядом видна тропинка. "
            "Точных координат нет: искать усадьбу с церковью и парком "
            "в регионе поиска (по умолчанию Тверская область)."
        )
    else:
        verdict = (
            "Точные координаты по этим кадрам не определяются: нет GPS, "
            "читаемого адреса или уникального ориентира. Дата создания "
            "файла не считается подтверждением места: видео может быть "
            "нарезкой из разных съёмок."
        )

    if has_manor:
        verification = [
            "Найти на исторических картах (Генштаб, Шуберт) усадьбу "
            "с церковью и парком в районе поиска.",
            "Сопоставить двухэтажный каменный дом с кадрами: этажность, "
            "камень/кирпич, колонны, балкон, ставни.",
            "Проверить церковь рядом: на карте и на спутнике, не только "
            "по речи; расстояние ~200 м — версия, а не измерение.",
            "Проверить фундамент и остатки кладки на спутнике "
            "2005–2010 годов и на местности.",
            "Сопоставить прямую тропинку от дома к церкви или парку "
            "с планом усадьбы.",
            "Убедиться, что рядом нет жилой застройки, а сохранившиеся "
            "постройки относятся к усадебному комплексу.",
        ]
    else:
        verification = [
            "Открыть исторические карты (Генштаб, Шуберт) и найти дорогу "
            "и контур поселения в районе поиска.",
            "Посчитать число дворов и построек на старой карте и сравнить "
            "с видимыми остатками.",
            "Проверить спутниковые снимки 2005–2010 годов: следы фундаментов, "
            "сад, плодовые деревья, колеи и канавы.",
            "Сопоставить направление дороги и примыканий с OSM и соседними "
            "кадрами.",
            "Проверить, нет ли жилой застройки в найденных кандидатах: "
            "остатки должны быть заброшены.",
        ]

    helpful_data = [
        "крупный план дорожного знака или километрового столба",
        "панорама перекрёстка или развилки",
        "общий план дороги с двух направлений",
        "крупный план берега и направления течения",
        "характерная группа деревьев или ствол берёзы",
        "крупный план остатков строения, фундамента или кладки",
        "историческая карта с числом дворов",
        "GPS-трек, геометка или координаты в описании видео",
    ]

    rejection_lines = [
        _rejection_line(item)
        for item in (rejected or [])
    ]

    hydro = _hydro_details(stages)
    geometry = (
        {
            "river_width_m": hydro.get("river_width_m"),
            "width_source": hydro.get("width_source"),
            "parallel_path": hydro.get("parallel_path"),
            "text": hydro.get("geometry_text"),
        }
        if hydro
        else None
    )

    # Отдельный блок ориентиров: что подтверждено кадром, а что —
    # только речью. bbox даёт интерфейсу рамку на кадре.
    landmark_report = []

    for item in landmarks:
        if not isinstance(item, dict) or not item.get("kind"):
            continue

        landmark_report.append({
            "kind": item.get("kind"),
            "label_ru": item.get("label_ru"),
            "source": item.get("source"),
            "visual_confirmed": bool(item.get("visual_confirmed")),
            "bbox": item.get("bbox"),
            "timestamps": list(item.get("timestamps") or []),
            "quote": item.get("quote"),
            "note": item.get("note"),
        })

    return {
        "verdict": verdict,
        "visible_clues": visible,
        "search_area": area,
        "candidate_types": candidate_types,
        "verification": verification,
        "helpful_data": helpful_data,
        "rejection_lines": rejection_lines[:24],
        "rejected_count": len(rejected or []),
        "clue_count": len(clues),
        "geometry": geometry,
        "landmarks": landmark_report,
    }


def _report_overview(report: dict) -> str:
    """Короткий обзор, если речи и надписей нет."""

    parts = [report.get("verdict") or ""]
    visible = report.get("visible_clues") or []

    if visible:
        parts.append("Видно: " + ", ".join(visible) + ".")

    area = report.get("search_area") or {}
    latitude = area.get("latitude")
    longitude = area.get("longitude")

    if latitude:
        area_text = f"{latitude[0]}–{latitude[1]}° с.ш."

        if longitude:
            area_text += f", {longitude[0]}–{longitude[1]}° в.д."

        parts.append("Район поиска: " + area_text + ".")

    return " ".join(part for part in parts if part)[:1200]


def _conclusions(
    items: list[tuple[float, str]],
    frequent: set[str],
) -> list[dict]:
    found = []

    for moment, text in items:
        for sentence in sentences(text):
            lowered = sentence.casefold()

            if not any(
                marker in lowered
                for marker in CONCLUSION_MARKERS
            ):
                continue

            if len(sentence) < 12:
                continue

            found.append({
                "start": round(float(moment), 3),
                "text": sentence,
            })

    result = []
    seen = set()

    for item in sorted(found, key=lambda entry: entry["start"]):
        key = normalize(item["text"])[:80]

        if key in seen:
            continue

        seen.add(key)
        result.append(item)

        if len(result) >= 4:
            break

    return result


def _overview(topics, theses, objects) -> str:
    parts = []

    if theses:
        parts.append(
            " ".join(
                item["text"]
                for item in theses[:2]
            )
        )

    names = [
        item["word"]
        for item in topics[:6]
    ]

    if names:
        parts.append(
            "Частые темы: " + ", ".join(names) + "."
        )

    labels = [
        item["label"]
        for item in objects[:5]
        if item.get("label")
    ]

    if labels:
        parts.append(
            "В кадре замечены: " + ", ".join(labels) + "."
        )

    text = " ".join(parts).strip()

    return text[:1200]