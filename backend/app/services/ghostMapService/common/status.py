"""Чтение/запись JSON-статусов и логов фоновых генераций.

Ghost-модули дублировали одну и ту же логику: JSON с ensure_ascii=False,
запись лога с UTC-меткой и молчаливое проглатывание OSError. Здесь —
единая точка, чтобы формат артефактов не расходился.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError):
        return default


def write_json(path: Path, payload) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def append_log(path: Path, message: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now(timezone.utc).isoformat()} {message}"

    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    except OSError:
        pass


__all__ = ["append_log", "read_json", "write_json"]
