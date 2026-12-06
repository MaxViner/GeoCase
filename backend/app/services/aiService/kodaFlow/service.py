"""Полный цикл: задание → payload → поток → overrides → пересчёт.

Здесь собраны только чтение задания и связка модулей. Никаких
HTTP-вызовов и никакой гео-логики: транспорт в client, маппинг
в mapper, пересчёт отдаётся вызывающему (endpoint вызывает
recount.recompute сам, чтобы держать права и ошибки на уровне API).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from app.core.jobs import load_job
from app.services.aiService.kodaFlow import mapper
from app.services.aiService.kodaFlow.flowConfig import (
    get_flow_settings,
    is_configured,
    not_configured_message,
)
from app.services.aiService.kodaFlow.prompt import build_prompt
from app.services.aiService.location_prompt import _region_text, _known_area
from app.storage import StorageService
from app.utils.errors import JobNotFound
from app.services.aiService.kodaFlow import client


class FlowUnavailable(RuntimeError):
    """Поток недоступен или ответил некорректно."""


# Кадры берутся из этих стадий по приоритету: финальный визуальный
# анализ, затем старые этапы, затем ориентиры.
FRAME_STAGES = (
    "visual_analysis",
    "visual_profile",
    "scene_objects",
    "landmarks",
)


def collect_frames(job: dict, limit: int) -> list[dict]:
    """Выбрать самые информативные кадры.

    Поток получает не «равномерную нарезку», а 3–5 кадров, несущих
    гео-улики: читаемый текст (указатели, таблички), сильные улики
    (здание, вода, дорога, транспорт), разнообразие сцен. Равномерная
    страховка добавляется, только если улики не покрывают весь ролик.
    Файлы, которых нет на диске, пропускаются.
    """

    stages = job.get("stages") or {}
    storage = StorageService.for_job(job["id"])

    candidates: list[dict] = []
    seen: set[str] = set()

    for stage_name in FRAME_STAGES:
        stage = stages.get(stage_name) or {}

        if stage.get("status") not in ("completed", "partial"):
            continue

        for frame in (stage.get("result") or {}).get("frames") or []:
            if not isinstance(frame, dict):
                continue

            artifact = frame.get("artifact") or frame.get("frame_artifact")

            if not isinstance(artifact, str) or artifact in seen:
                continue

            seen.add(artifact)
            candidates.append(_candidate(frame, artifact))

    if not candidates:
        candidates = _from_observations(stages, seen)

    return _informative(candidates, limit, storage)


def _candidate(frame: dict, artifact: str) -> dict:
    """Извлечь из кадра всё, что нужно для скоринга и описания."""

    geo_clues = [
        item for item in (frame.get("geo_clues") or [])
        if isinstance(item, dict)
    ]

    texts = [
        item for item in (frame.get("text_observations") or [])
        if isinstance(item, dict)
    ]

    objects = [
        str(item.get("label") or "")
        for item in (frame.get("objects") or [])
        if isinstance(item, dict)
    ]

    summary = frame.get("frame_summary") or {}

    return {
        "timestamp": frame.get("timestamp"),
        "artifact": artifact,
        "mime": _mime(artifact),
        "scene": (frame.get("scene") or {}).get("scene_area")
        if isinstance(frame.get("scene"), dict)
        else frame.get("scene"),
        "geo_clues": geo_clues,
        "texts": texts,
        "objects": objects,
        "summary": summary if isinstance(summary, dict) else {},
        "metrics": frame.get("metrics") or {},
    }


# Классы и улики, которые реально помогают искать место. Вес —
# вклад в «информативность» кадра; порядок внутри группы важен для
# токенов разнообразия.
_GEO_WEIGHTS = {
    "settlement entrance sign": 3.0,
    "information signboard": 3.0,
    "kilometer post": 3.0,
    "road sign or post": 2.5,
    "bus stop": 2.5,
    "memorial stele": 2.5,
    "building": 2.0,
    "house": 2.0,
    "ruins": 2.0,
    "river": 2.0,
    "water": 2.0,
    "lake": 2.0,
    "bridge": 2.0,
    "railway": 2.0,
    "church": 2.0,
    "road": 1.2,
    "power lines": 1.0,
    "fence": 0.8,
}

_METRIC_BONUS = {
    "water": 1.5,
    "asphalt": 0.8,
    "snow": 0.6,
    "sky": 0.4,
}


def _frame_score(candidate: dict) -> float:
    """Оценка информативности кадра по уже извлечённым данным."""

    score = 0.0

    # Текст на кадре — самая сильная зацепка для поиска.
    for text in candidate["texts"]:
        excerpt = str(text.get("text") or text.get("excerpt") or "").strip()

        if excerpt:
            score += 3.0 + min(len(excerpt), 40) * 0.05

    for clue in candidate["geo_clues"]:
        label = str(clue.get("label") or "")
        weight = _GEO_WEIGHTS.get(label, 0.6)

        if clue.get("is_strong"):
            weight += 1.5

        if str(clue.get("match_priority") or "") == "high":
            weight += 0.5

        if clue.get("description"):
            weight += 0.2

        score += weight

    summary = candidate["summary"]

    if summary.get("has_strong_clues"):
        score += 1.0

    score += 0.5 * min(int(summary.get("strong_clue_count") or 0), 3)

    metrics = candidate["metrics"]

    for key, bonus in _METRIC_BONUS.items():
        value = metrics.get(key)

        if isinstance(value, (int, float)) and value > 5:
            score += bonus

    edge = metrics.get("edge_density")

    if isinstance(edge, (int, float)):
        score += min(edge, 100.0) / 100.0 * 0.5

    return round(score, 3)


def _feature_tokens(candidate: dict) -> set:
    """Признаки кадра для контроля разнообразия отбора."""

    tokens = set()

    for text in candidate["texts"]:
        excerpt = str(text.get("text") or text.get("excerpt") or "").strip()

        if excerpt:
            tokens.add(f"text:{excerpt[:24].casefold()}")

    for clue in candidate["geo_clues"]:
        label = str(clue.get("label") or "").strip().casefold()

        if label:
            tokens.add(f"clue:{label}")

    for label in candidate["objects"]:
        label = label.strip().casefold()

        if label:
            tokens.add(f"object:{label}")

    terrain = str(
        candidate["summary"].get("dominant_terrain") or ""
    ).casefold()

    if terrain:
        tokens.add(f"terrain:{terrain}")

    return tokens


def _informative(
    candidates: list[dict],
    limit: int,
    storage,
) -> list[dict]:
    """Жадный отбор: самый информативный кадр + новые признаки."""

    if limit <= 0 or not candidates:
        return []

    scored = sorted(
        candidates,
        key=lambda item: -_frame_score(item),
    )

    picked: list[dict] = []
    covered: set = set()
    per_scene: dict = {}

    for candidate in scored:
        if len(picked) >= limit:
            break

        tokens = _feature_tokens(candidate)

        # Не берём кадр, который не добавляет ни одного нового
        # признака (дубль того, что уже увидит поток).
        if tokens and tokens <= covered:
            continue

        # Не более двух кадров из одной сцены: силуэт сцены уже
        # представлен.
        scene_key = candidate.get("scene")

        if scene_key is not None:
            if per_scene.get(scene_key, 0) >= 2:
                continue

            per_scene[scene_key] = per_scene.get(scene_key, 0) + 1

        picked.append(candidate)
        covered |= tokens

    # Страховка: если сильных улик мало (например, кадры только
    # с лесом), добавляем лучшие по времени из необработанных.
    if len(picked) < min(3, limit):
        chosen = {id(item) for item in picked}

        for candidate in sorted(
            [item for item in candidates if id(item) not in chosen],
            key=lambda item: item.get("timestamp") or 0.0,
        ):
            if len(picked) >= min(3, limit):
                break

            picked.append(candidate)

    result = []

    for item in picked:
        clean = _public_frame(item, storage)

        if clean is not None:
            result.append(clean)

    return result


def _public_frame(candidate: dict, storage) -> dict | None:
    """Оставить только поля payload'а; проверить, что файл читается."""

    try:
        path = storage.resolve(candidate["artifact"])
    except (OSError, ValueError):
        return None

    if not path.is_file():
        return None

    clues = []

    for clue in candidate["geo_clues"]:
        clues.append({
            "label": clue.get("label"),
            "label_ru": clue.get("label_ru"),
            "type": clue.get("type"),
            "strong": bool(clue.get("is_strong")),
            "confidence": clue.get("confidence"),
            "description": str(clue.get("description") or "")[:240],
        })

    texts = []

    for text in candidate["texts"]:
        value = str(text.get("text") or text.get("excerpt") or "").strip()

        if value:
            texts.append(value[:160])

    return {
        "timestamp": candidate.get("timestamp"),
        "artifact": candidate["artifact"],
        "mime": candidate["mime"],
        "score": _frame_score(candidate),
        "objects": sorted(set(candidate["objects"]))[:12],
        "geo_clue_labels": sorted(
            {
                str(clue.get("label") or "")
                for clue in candidate["geo_clues"]
                if clue.get("label")
            }
        )[:12],
        "texts": texts[:6],
        "size": path.stat().st_size,
    }


def _from_observations(stages: dict, seen: set) -> list[dict]:
    """Запасной источник кадров: observations визуальных стадий.

    Возвращает ту же структуру, что и _candidate: скоринг и payload
    читают единый формат, иначе observation-кадра выпадут по KeyError.
    """

    result = []

    for stage_name in FRAME_STAGES:
        stage = stages.get(stage_name) or {}

        for item in stage.get("observations") or []:
            if not isinstance(item, dict):
                continue

            artifact = item.get("frame_artifact") or item.get("artifact")

            if not isinstance(artifact, str) or artifact in seen:
                continue

            if not _looks_image(artifact):
                continue

            seen.add(artifact)

            frame = dict(item)
            frame["timestamp"] = item.get("start")
            result.append(_candidate(frame, artifact))

    return result


def _looks_image(artifact: str) -> bool:
    return Path(str(artifact)).suffix.lower() in {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
    }


def _mime(artifact: str) -> str:
    suffix = Path(str(artifact)).suffix.lower()

    return {
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(suffix, "image/jpeg")


def build_evidence(job: dict) -> dict:
    """Компактный набор улик для промпта.

    Только то, что помогает сузить место: топонимы, тексты, дорога,
    ландшафт, конспект, гипотезы. Полный отчёт не пересылается —
    поток получает выжимку, а не весь JSON.
    """

    stages = job.get("stages") or {}
    dossier = _stage_result(stages, "location_evidence").get("dossier") or {}

    summary = _stage_result(stages, "summary")
    visual = _stage_result(stages, "visual_analysis")
    place = _stage_result(stages, "place_profile") or _stage_result(
        stages,
        "landmarks",
    )
    metadata = _stage_result(stages, "metadata")
    evidence = _stage_result(stages, "location_evidence")

    return {
        "video": {
            "name": job.get("name"),
            "duration": metadata.get("duration"),
            "created_at": metadata.get("created_at"),
            "gps": (metadata.get("gps") or [])[:4],
        },
        "summary": {
            "overview": summary.get("overview"),
            "topics": (summary.get("topics") or [])[:8],
            "theses": (summary.get("theses") or [])[:8],
        },
        "coordinates": evidence.get("coordinates") or {},
        "place_candidates": [
            {
                "text": item.get("text"),
                "confidence": item.get("confidence"),
            }
            for item in (dossier.get("place_candidates") or [])[:12]
            if isinstance(item, dict)
        ],
        "road_candidates": [
            item
            for item in (dossier.get("road_candidates") or [])[:8]
            if isinstance(item, dict)
        ],
        "country_candidates": [
            {
                "code": item.get("code"),
                "name": item.get("name"),
                "score": item.get("score"),
            }
            for item in (dossier.get("country_candidates") or [])[:4]
            if isinstance(item, dict)
        ],
        "hypotheses": [
            {
                "statement": item.get("statement"),
                "confidence": item.get("confidence"),
                "region": item.get("region"),
                "next_check": item.get("next_check"),
            }
            for item in (dossier.get("hypotheses") or [])[:6]
            if isinstance(item, dict)
        ],
        "text_clues": _text_clues(stages),
        "landmarks": {
            "items": [
                {
                    "label": item.get("label") or item.get("name"),
                    "kind": item.get("kind"),
                    "confidence": item.get("confidence"),
                }
                for item in (place.get("landmarks") or [])[:16]
                if isinstance(item, dict)
            ],
        },
        "landscape": (
            (visual.get("profile") or {}).get("landscape")
            or (place.get("landscape") or [])
        )[:8],
        "road": {
            "episodes": [
                {
                    "summary": item.get("summary") or item.get("note"),
                    "road_ref": item.get("road_ref"),
                }
                for item in ((place.get("road") or {}).get("episodes") or [])[:6]
                if isinstance(item, dict)
            ],
        },
        "location_prompt": _stage_result(
            stages,
            "location_prompt",
        ).get("prompt"),
        # Регион поиска — жёсткое ограничение: кандидаты только здесь.
        "search_region": _region_text(
            stages, {}, None
        ),
        "known_area": _known_area(stages),
    }


def _text_clues(stages: dict) -> list[dict]:
    """Надписи и упоминания мест из улик: самое ценное для поиска."""

    result = []

    for item in _evidence_items(stages):
        kind = str(item.get("kind") or item.get("type") or "")

        if kind not in (
            "place_mention",
            "address",
            "place_name",
            "sign_text",
            "km_post",
        ):
            continue

        details = item.get("details") or {}
        text = (
            details.get("place")
            or details.get("raw_text")
            or item.get("observed")
            or item.get("text")
        )

        if not text:
            continue

        result.append({
            "kind": kind,
            "text": str(text)[:160],
            "weight": item.get("weight") or item.get("confidence"),
            "start": item.get("start"),
            "validation": details.get("validation"),
        })

    return result[:30]


def _evidence_items(stages: dict) -> list[dict]:
    """Улики из артефакта location_evidence (или из result)."""

    result = _stage_result(stages, "location_evidence")
    items = result.get("evidence")

    if isinstance(items, list) and items:
        return [item for item in items if isinstance(item, dict)]

    artifact = result.get("artifact")

    if not isinstance(artifact, str) or not artifact:
        return []

    try:
        job_id = result.get("job_id") or ""
        path = _resolve_artifact(job_id, artifact)

        if path is None:
            return []

        payload = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError):
        return []

    items = payload.get("evidence") if isinstance(payload, dict) else None

    return [item for item in (items or []) if isinstance(item, dict)]


def _resolve_artifact(job_id: str, artifact: str) -> Path | None:
    path = Path(artifact)

    if path.is_absolute():
        return path if path.is_file() else None

    if not job_id:
        return None

    try:
        resolved = StorageService.for_job(job_id).resolve(artifact)
    except (OSError, ValueError):
        return None

    return resolved if resolved.is_file() else None


def _stage_result(stages: dict, name: str) -> dict:
    stage = stages.get(name) if isinstance(stages, dict) else None

    if not isinstance(stage, dict):
        return {}

    result = stage.get("result")

    return result if isinstance(result, dict) else {}


def build_description(job: dict) -> str:
    """Текстовое описание съёмки для промпта потока."""

    stages = job.get("stages") or {}
    summary = _stage_result(stages, "summary")
    evidence = _stage_result(stages, "location_evidence")
    dossier = evidence.get("dossier") or {}

    parts = []

    overview = str(summary.get("overview") or "").strip()

    if overview:
        parts.append(f"КОНСПЕКТ: {overview}")

    theses = [
        str(item).strip()
        for item in (summary.get("theses") or [])[:6]
        if str(item).strip()
    ]

    if theses:
        parts.append("ТЕЗИСЫ:\n- " + "\n- ".join(theses))

    label = str(dossier.get("confidence_label") or "").strip()

    if label:
        parts.append(f"ТЕКУЩАЯ ОЦЕНКА СИСТЕМЫ: {label}")

    note = str(dossier.get("summary") or "").strip()

    if note:
        parts.append(f"ВЫВОД ДВИЖКА: {note[:1200]}")

    prompt = str(_stage_result(stages, "location_prompt").get("prompt") or "")

    if prompt:
        parts.append(f"ПОИСКОВЫЙ ЗАПРОС ЭТАПА: {prompt[:2000]}")

    return "\n\n".join(parts)


def build_job_payload(
    job_id: str,
    *,
    max_frames: int | None = None,
    include_base64: bool | None = None,
) -> dict:
    """Собрать payload для потока по заданию.

    Возвращает dict с ключами: payload, prompt, frames, job.
    Бросает JobNotFound, если задания нет, и FlowUnavailable,
    если нет ни одного кадра и нет описания.
    """

    if not is_configured():
        raise FlowUnavailable(not_configured_message())

    job = load_job(job_id)
    settings = get_flow_settings()
    limit = max_frames or settings["max_frames"]

    frames = collect_frames(job, limit)
    description = build_description(job)
    evidence = build_evidence(job)

    if not frames and not description and not evidence.get("text_clues"):
        raise FlowUnavailable(
            "В задании нет ни кадров, ни текстовых улик: потоку "
            "нечего анализировать. Дождитесь этапов visual_analysis "
            "или summary."
        )

    run_id = uuid4().hex
    storage = StorageService.for_job(job_id)
    frames = client.copy_frames(frames, storage, job_id, run_id)

    base64_env = os.getenv("KODA_FLOW_INCLUDE_BASE64")
    want_base64 = (
        include_base64
        if include_base64 is not None
        else (base64_env or "").strip().lower() in {"1", "true", "yes", "on"}
    )

    if want_base64:
        _attach_bytes(frames, storage)

    payload = client.build_payload(
        job_id,
        description,
        evidence,
        frames,
        include_base64=want_base64,
    )

    return {
        "job": job,
        "payload": payload,
        "prompt": build_prompt(payload),
        "frames": frames,
        "run_id": run_id,
    }


def _attach_bytes(frames: list[dict], storage) -> None:
    """Дочитать файлы кадров для base64-передачи (по запросу)."""

    limit = 4 * 1024 * 1024

    for frame in frames:
        try:
            path = storage.resolve(frame["artifact"])

            if path.is_file() and path.stat().st_size <= limit:
                frame["bytes"] = path.read_bytes()

        except (OSError, ValueError):
            continue


def ask_flow(
    job_id: str,
    *,
    max_frames: int | None = None,
    include_base64: bool | None = None,
) -> dict:
    """Собрать payload, вызвать поток и замаппить ответ.

    Возвращает: payload, prompt, answer (raw), overrides, hypotheses,
    notes, summary, frames. Ошибки транспорта поднимаёт как
    FlowServiceError / FlowNotConfigured из client.
    """

    built = build_job_payload(
        job_id,
        max_frames=max_frames,
        include_base64=include_base64,
    )

    answer = client.send_request(built["payload"])
    mapped = mapper.map_answer(answer)

    return {
        **built,
        "answer": answer,
        **mapped,
    }


__all__ = [
    "FlowUnavailable",
    "ask_flow",
    "build_description",
    "build_evidence",
    "build_job_payload",
    "collect_frames",
]
