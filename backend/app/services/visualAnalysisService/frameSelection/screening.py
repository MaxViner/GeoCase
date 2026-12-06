"""Быстрый скрининг всего видео.

Один проход ffmpeg вытаскивает кадры на низком FPS и уменьшенном
разрешении. Дальше работают дешёвые сигналы по серым матрицам:
движение, резкость, энтропия и плотность краёв. Полное разрешение
не нужно — по этим сигналам видно, где искать информативные кадры.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import cv2

from app.config import SCREENING_FPS, SCREENING_RESOLUTION
from app.utils.commands import command


def screening_frames(
    video: Path,
    folder: Path,
    duration: float,
    *,
    fps: float = SCREENING_FPS,
    resolution: int = SCREENING_RESOLUTION,
) -> list[dict]:
    """Вернуть кадры скрининга: timestamp и серая матрица."""

    fps = max(0.1, float(fps))
    resolution = max(64, int(resolution))

    with TemporaryDirectory(
        prefix=".frame-selection-",
        dir=folder,
    ) as temporary:
        target = Path(temporary) / "screen_%05d.jpg"

        command([
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v", "error",
            "-i", str(video),
            "-vf", f"fps={fps},scale={resolution}:-2",
            "-q:v", "5",
            str(target),
        ])

        samples = []

        for path in sorted(Path(temporary).glob("screen_*.jpg")):
            timestamp = len(samples) / fps

            if duration > 0 and timestamp > duration + 0.5:
                break

            gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)

            if gray is None:
                continue

            samples.append({
                "timestamp": round(min(timestamp, max(duration, 0.0)), 3),
                "gray": gray,
            })

    return samples
