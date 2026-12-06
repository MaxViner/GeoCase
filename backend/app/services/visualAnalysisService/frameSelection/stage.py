"""Стадия автоматического отбора кадров.

Скрининг идёт по всему ролику, но на низком FPS и уменьшенном
разрешении. Финальные кадры извлекаются в полном разрешении только
для отобранных моментов; их артефакты используют visual_analysis и
place_profile. Бюджет — потолок, а не цель.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

from app.config import SCREENING_FPS, SCREENING_RESOLUTION
from app.services.visualAnalysisService.frameSelection.clustering import (
    boundaries,
    cluster_samples,
)
from app.services.visualAnalysisService.frameSelection.scoring import score_samples
from app.services.visualAnalysisService.frameSelection.screening import screening_frames
from app.services.visualAnalysisService.frameSelection.selector import select_indices
from app.services.mediaService.ffmpeg import extract_frame
from app.services.mediaService.frames import analysis_frame_count
from app.storage import StorageService


META_FILE = "frame_selection.json"
PREFIX = "selected"


def extract_frame_selection(
    storage: StorageService,
    video: Path,
    duration: float,
    stages: dict,
    options: dict,
    progress: Callable[[float, str], None],
) -> dict:
    """Отобрать кадры под бюджет и сохранить их артефакты."""

    started = time.perf_counter()
    budget = analysis_frame_count(options)

    progress(0.0, "Скрининг видео: низкий FPS и уменьшенное разрешение")

    samples = screening_frames(
        video,
        storage.run_dir,
        duration,
    )

    if not samples:
        raise RuntimeError(
            "Скрининг не вернул ни одного кадра."
        )

    progress(30.0, f"Скрининг: просмотрено {len(samples)} кадров")

    clusters = cluster_samples(samples, stages)
    scores, signals = score_samples(samples, boundaries(clusters))
    selected = select_indices(
        samples,
        scores,
        clusters,
        duration,
        budget,
    )

    frames = []
    total = max(len(selected), 1)

    for position, index in enumerate(selected):
        progress(
            40.0 + position / total * 55.0,
            f"Извлекаю отобранные кадры: {position + 1} из {len(selected)}",
        )

        destination = storage.run_path(
            f"{PREFIX}_{position:03d}.jpg"
        )
        extract_frame(
            video,
            destination,
            float(samples[index]["timestamp"]),
        )

        frames.append({
            "timestamp": round(float(samples[index]["timestamp"]), 3),
            "artifact": storage.relative(destination),
            "score": round(float(scores[index]), 3),
            "cluster": int(clusters[index]),
            "signals": signals[index],
        })

    timings = {
        "total": int(round((time.perf_counter() - started) * 1000)),
    }

    result = {
        "enabled": True,
        "budget": budget,
        "scanned_frames": len(samples),
        "selected_frames": len(frames),
        "screening_fps": SCREENING_FPS,
        "screening_resolution": SCREENING_RESOLUTION,
        "budget_used_percent": round(
            len(frames) / budget * 100.0,
            1,
        ),
        "clusters": len(set(clusters)),
        "frames": frames,
        "selection_reason": (
            "лучшие кадры по кластерам сцен + страховочная "
            "равномерная выборка, жёсткий бюджет"
        ),
        "timings_ms": timings,
        "note": (
            "Кадры отобраны автоматически: скрининг на низком "
            "разрешении, тяжёлые модели работают только по выбранным "
            "кадрам. max_frames — верхняя граница бюджета."
        ),
    }

    meta = {
        key: value
        for key, value in result.items()
        if key != "frames"
    }
    meta["frames"] = frames
    path = storage.run_path(META_FILE)
    path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    result["artifact"] = storage.relative(path)

    progress(100.0, "Отбор кадров завершён")

    return result
