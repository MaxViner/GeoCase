"""Ленивая загрузка zero-shot моделей для гео-улик.

Модели большие, поэтому они не импортируются и не скачиваются при
старте backend. Первый вызов детектора или сегментатора загружает
нужную модель один раз на процесс.

Если transformers/torch недоступны, нет сети или не хватает памяти,
модуль возвращает None и сохраняет причину. Стадия визуального
анализа из-за этого не падает: geo_clues остаются пустыми, а
ошибка видна в отчёте и тестовом эндпоинте.
"""

from __future__ import annotations

import math
import os
import time
from threading import RLock

from app.utils.device import describe as device_describe
from app.utils.device import torch_device


DETECTOR_MODEL_ID = os.getenv(
    "GEO_CLUES_DETECTOR_MODEL",
    "IDEA-Research/grounding-dino-tiny",
)

SEGMENTER_MODEL_ID = os.getenv(
    "GEO_CLUES_SEGMENTER_MODEL",
    "facebook/sam2.1-hiera-tiny",
)

BOX_THRESHOLD = float(os.getenv("GEO_CLUES_BOX_THRESHOLD", "0.35"))
TEXT_THRESHOLD = float(os.getenv("GEO_CLUES_TEXT_THRESHOLD", "0.35"))


_LOCK = RLock()

_DETECTOR = None
_DETECTOR_ERROR: str | None = None
_DETECTOR_RETRY_AT: float = 0.0

_SEGMENTER = None
_SEGMENTER_ERROR: str | None = None
_SEGMENTER_RETRY_AT: float = 0.0

# Транзиентный сбой (нет сети, таймаут, не хватило памяти) нельзя
# запоминать навсегда: иначе первая неудачная попытка отключает
# детектор до перезапуска процесса, даже когда модели уже лежат в
# кэше. Повтор пробуем не чаще, чем раз в этот интервал.
RETRY_AFTER_SECONDS = float(os.getenv("GEO_CLUES_RETRY_AFTER", "300"))

# Ошибки, которые не пройдут сами собой: пакета нет или функциональность
# выключена явно. Их кешируем до reset()/перезапуска.
_FATAL_MARKERS = (
    "no module named",
    "modulenotfounderror",
    "importerror",
    "geocluesdisable",
    "отключены",
)


def _is_transient(error: BaseException | str) -> bool:
    """Может ли ошибка загрузки пройти при повторной попытке."""

    text = str(error or "").casefold()

    if not text:
        return True

    if any(marker in text for marker in _FATAL_MARKERS):
        return False

    return True


def _disabled() -> bool:
    return os.getenv(
        "GEO_CLUES_DISABLE",
        "",
    ).strip().lower() in {"1", "true", "yes", "on"}


def load_detector():
    """Загрузить Grounding DINO tiny и вернуть (processor, model)."""

    global _DETECTOR, _DETECTOR_ERROR, _DETECTOR_RETRY_AT

    if _disabled():
        _DETECTOR_ERROR = "Гео-улики отключены через GEO_CLUES_DISABLE."
        return None

    with _LOCK:
        if _DETECTOR is not None:
            return _DETECTOR

        if _DETECTOR_ERROR is not None:
            # Фатальная ошибка остаётся до reset(); транзиентную
            # повторяем по истечении интервала.
            if _DETECTOR_RETRY_AT > time.monotonic():
                return None

            _DETECTOR_ERROR = None

        try:
            import torch
            from transformers import (
                AutoModelForZeroShotObjectDetection,
                AutoProcessor,
            )

            processor = AutoProcessor.from_pretrained(
                DETECTOR_MODEL_ID,
            )
            model = (
                AutoModelForZeroShotObjectDetection
                .from_pretrained(DETECTOR_MODEL_ID)
            )
            model.to(torch_device())
            model.eval()

            # На CPU градиенты не нужны и только занимают память.
            torch.set_grad_enabled(False)

            _DETECTOR = (processor, model)
            _DETECTOR_ERROR = None

        except Exception as error:  # pragma: no cover - зависит от сети
            _DETECTOR_ERROR = str(error)[:1000]
            _DETECTOR = None
            _DETECTOR_RETRY_AT = (
                time.monotonic() + RETRY_AFTER_SECONDS
                if _is_transient(error)
                else math.inf
            )

        return _DETECTOR


def load_segmenter():
    """Загрузить SAM2.1 hiera tiny и вернуть (processor, model)."""

    global _SEGMENTER, _SEGMENTER_ERROR, _SEGMENTER_RETRY_AT

    if _disabled():
        _SEGMENTER_ERROR = "Гео-улики отключены через GEO_CLUES_DISABLE."
        return None

    with _LOCK:
        if _SEGMENTER is not None:
            return _SEGMENTER

        if _SEGMENTER_ERROR is not None:
            if _SEGMENTER_RETRY_AT > time.monotonic():
                return None

            _SEGMENTER_ERROR = None

        try:
            import torch
            from transformers import Sam2Model, Sam2Processor

            processor = Sam2Processor.from_pretrained(
                SEGMENTER_MODEL_ID,
            )
            model = Sam2Model.from_pretrained(
                SEGMENTER_MODEL_ID,
            )
            model.to(torch_device())
            model.eval()

            torch.set_grad_enabled(False)

            _SEGMENTER = (processor, model)
            _SEGMENTER_ERROR = None

        except Exception as error:  # pragma: no cover - зависит от сети
            _SEGMENTER_ERROR = str(error)[:1000]
            _SEGMENTER = None
            _SEGMENTER_RETRY_AT = (
                time.monotonic() + RETRY_AFTER_SECONDS
                if _is_transient(error)
                else math.inf
            )

        return _SEGMENTER


def detector_loaded() -> bool:
    return _DETECTOR is not None


def segmenter_loaded() -> bool:
    return _SEGMENTER is not None


def detector_error() -> str | None:
    return _DETECTOR_ERROR


def segmenter_error() -> str | None:
    return _SEGMENTER_ERROR


def _state(
    loaded: bool,
    error: str | None,
    retry_at: float,
    now: float,
) -> str:
    """Честное состояние модели для отчёта и интерфейса.

    «Не загружена» и «недоступна» — разные вещи: модель грузится
    лениво, поэтому до первого кадра она обязана быть не загружена.
    Выдавать это как недоступность — значит врать пользователю.
    """

    if _disabled():
        return "disabled"

    if loaded:
        return "loaded"

    if error is None:
        return "not_loaded_yet"

    if retry_at is math.inf:
        return "failed_fatal"

    if retry_at > now:
        return "failed_transient"

    return "retry_scheduled"


def status() -> dict:
    """Состояние моделей без попытки их загрузить."""

    now = time.monotonic()

    return {
        "enabled": not _disabled(),
        "device": device_describe(),
        "detector": {
            "model": DETECTOR_MODEL_ID,
            "loaded": _DETECTOR is not None,
            "error": _DETECTOR_ERROR,
            "state": _state(
                _DETECTOR is not None,
                _DETECTOR_ERROR,
                _DETECTOR_RETRY_AT,
                now,
            ),
            "retry_in_seconds": (
                max(0, int(_DETECTOR_RETRY_AT - now))
                if _DETECTOR_RETRY_AT not in (0.0, math.inf)
                else None
            ),
        },
        "segmenter": {
            "model": SEGMENTER_MODEL_ID,
            "loaded": _SEGMENTER is not None,
            "error": _SEGMENTER_ERROR,
            "state": _state(
                _SEGMENTER is not None,
                _SEGMENTER_ERROR,
                _SEGMENTER_RETRY_AT,
                now,
            ),
            "retry_in_seconds": (
                max(0, int(_SEGMENTER_RETRY_AT - now))
                if _SEGMENTER_RETRY_AT not in (0.0, math.inf)
                else None
            ),
        },
        "thresholds": {
            "box_threshold": BOX_THRESHOLD,
            "text_threshold": TEXT_THRESHOLD,
        },
    }


def reset() -> None:
    """Сбросить кэш моделей — используется тестами и повторным прогоном."""

    global _DETECTOR, _DETECTOR_ERROR, _DETECTOR_RETRY_AT
    global _SEGMENTER, _SEGMENTER_ERROR, _SEGMENTER_RETRY_AT

    with _LOCK:
        _DETECTOR = None
        _DETECTOR_ERROR = None
        _DETECTOR_RETRY_AT = 0.0
        _SEGMENTER = None
        _SEGMENTER_ERROR = None
        _SEGMENTER_RETRY_AT = 0.0
