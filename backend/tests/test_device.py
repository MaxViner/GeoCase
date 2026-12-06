"""Выбор устройства для моделей (GPU-автодетект).

Тесты не требуют GPU: проверяют, что helper всегда отдаёт
корректное устройство и провайдеры, а CPU — надёжный фолбэк.
"""

from __future__ import annotations

from app.utils import device


def test_torch_device_is_known():
    assert device.torch_device() in {"cpu", "cuda", "mps"}


def test_onnx_providers_always_include_cpu():
    providers = device.onnx_providers()

    assert providers
    assert providers[-1] == "CPUExecutionProvider"


def test_describe_has_expected_keys():
    info = device.describe()

    assert info["torch_device"] in {"cpu", "cuda", "mps"}
    assert isinstance(info["onnx_providers"], list)
    assert "cuda_available" in info


def test_ai_device_env_forces_cpu(monkeypatch):
    monkeypatch.setenv("AI_DEVICE", "cpu")

    assert device.torch_device() == "cpu"
