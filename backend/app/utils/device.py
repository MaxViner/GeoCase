"""Выбор устройства для тяжёлых моделей.

На машине без NVIDIA/CUDA всё работает на CPU, как раньше. Но если
доступна CUDA (или MPS на Apple Silicon), модели и входы уходят на
GPU: это главный резерв ускорения визуального анализа.

Устройство можно задать явно через ``AI_DEVICE``:

- ``auto`` (по умолчанию) — CUDA, затем MPS, иначе CPU;
- ``cpu`` — принудительно CPU;
- ``cuda`` / ``mps`` — принудительно, с падением на CPU, если
  устройство недоступно.

Модуль не импортирует torch на уровне модуля: отсутствие torch не
должно ломать backend.
"""

from __future__ import annotations

import os


def _requested() -> str:
    return os.getenv("AI_DEVICE", "auto").strip().lower() or "auto"


def torch_device() -> str:
    """Устройство для torch-моделей: ``cuda``/``mps``/``cpu``."""

    requested = _requested()

    try:
        import torch
    except Exception:  # noqa: BLE001 - torch может отсутствовать
        return "cpu"

    cuda_ready = False
    mps_ready = False

    try:
        cuda_ready = bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        cuda_ready = False

    try:
        mps_ready = bool(
            getattr(torch.backends, "mps", None)
            and torch.backends.mps.is_available()
        )
    except Exception:  # noqa: BLE001
        mps_ready = False

    if requested in {"cpu", "cuda", "mps"}:
        if requested == "cuda" and not cuda_ready:
            return "cpu"

        if requested == "mps" and not mps_ready:
            return "cpu"

        return requested

    if cuda_ready:
        return "cuda"

    if mps_ready:
        return "mps"

    return "cpu"


def onnx_providers() -> list[str]:
    """Провайдеры ONNX Runtime с приоритетом GPU, если он доступен."""

    try:
        import onnxruntime as ort
    except Exception:  # noqa: BLE001
        return ["CPUExecutionProvider"]

    try:
        available = set(ort.get_available_providers())
    except Exception:  # noqa: BLE001
        return ["CPUExecutionProvider"]

    preferred = [
        "CUDAExecutionProvider",
        "DmlExecutionProvider",
        "CoreMLExecutionProvider",
    ]
    providers = [name for name in preferred if name in available]

    providers.append("CPUExecutionProvider")

    return providers


def onnx_use_cuda() -> bool:
    """Использовать ли CUDA в OCR (RapidOCR принимает флаг use_cuda)."""

    return "CUDAExecutionProvider" in onnx_providers()


def describe() -> dict:
    """Короткая сводка для статуса стадии и интерфейса."""

    device = torch_device()
    info: dict = {
        "torch_device": device,
        "ai_device_env": _requested(),
        "cuda_available": False,
        "mps_available": False,
        "gpu_name": None,
        "onnx_providers": onnx_providers(),
    }

    try:
        import torch

        info["cuda_available"] = bool(torch.cuda.is_available())
        info["mps_available"] = bool(
            getattr(torch.backends, "mps", None)
            and torch.backends.mps.is_available()
        )

        if info["cuda_available"]:
            info["gpu_name"] = torch.cuda.get_device_name(0)
    except Exception:  # noqa: BLE001
        pass

    return info


__all__ = [
    "describe",
    "onnx_providers",
    "onnx_use_cuda",
    "torch_device",
]
