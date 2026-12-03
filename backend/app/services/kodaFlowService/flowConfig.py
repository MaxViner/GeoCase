"""Настройки интеграции с потоком Koda Desktop.

Поток (Flows β) слушает webhook на 127.0.0.1; адрес выдаётся
Koda Desktop при активации потока. Все значения — через
backend/.env, по аналогии с aiConfig.

Режимы (MODES):

- ``hypothesis`` — сборка локационной гипотезы: кадры + улики
  анализа → координаты/кандидаты для map_localization.
- ``object``     — «что это и где»: кроп объекта → идентификация
  + предположение о месте + поисковые запросы.

Каждый режим — отдельный webhook-адрес (отдельный поток в Koda
Desktop). Если адрес object не задан, запрос уходит в основной
webhook с полем ``mode`` — там поток может разветвиться блоком
«Выбор».
"""

import os

# Загрузка backend/.env в os.environ уже реализована в aiConfig
# (вызывается при импорте модуля). Переиспользуем её, чтобы не
# дублировать парсер и держать один источник настроек.
from app.services.aiService.aiConfig import _load_env_file


_load_env_file()

DEFAULT_TIMEOUT = 180
DEFAULT_MAX_FRAMES = 5

MODE_HYPOTHESIS = "hypothesis"
MODE_OBJECT = "object"

MODES = (MODE_HYPOTHESIS, MODE_OBJECT)


def _int_env(name: str, default: int) -> int:
    try:
        return max(5, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _enabled_default(url: str) -> bool:
    """По умолчанию функция включена, если адрес задан."""

    enabled = os.getenv("KODA_FLOW_ENABLED")

    if enabled is None:
        return bool(url)

    return enabled.strip().lower() not in {
        "",
        "0",
        "false",
        "no",
        "off",
    }


def normalize_mode(mode) -> str:
    """Неизвестный режим → hypothesis: обратная совместимость."""

    key = str(mode or MODE_HYPOTHESIS).strip().lower()

    return key if key in MODES else MODE_HYPOTHESIS


def get_flow_settings(mode=MODE_HYPOTHESIS) -> dict:
    """Настройки режима. Читаются при каждом вызове.

    ``webhook_url`` — адрес режима; для object без собственного
    адреса — основной webhook (режим различается полем ``mode``
    в payload).
    """

    mode = normalize_mode(mode)

    base_url = (os.getenv("KODA_FLOW_WEBHOOK_URL") or "").strip()

    if mode == MODE_OBJECT:
        url = (
            os.getenv("KODA_FLOW_OBJECT_WEBHOOK_URL") or ""
        ).strip() or base_url
    else:
        url = base_url

    return {
        "mode": mode,
        "enabled": _enabled_default(base_url),
        "webhook_url": url,
        "fallback_to_shared": bool(
            mode == MODE_OBJECT
            and url
            and url == base_url
            and not (
                os.getenv("KODA_FLOW_OBJECT_WEBHOOK_URL") or ""
            ).strip()
        ),
        "token": (os.getenv("KODA_FLOW_TOKEN") or "").strip(),
        "timeout": _int_env("KODA_FLOW_TIMEOUT", DEFAULT_TIMEOUT),
        "max_frames": _int_env("KODA_FLOW_MAX_FRAMES", DEFAULT_MAX_FRAMES),
    }


def is_configured(mode=MODE_HYPOTHESIS) -> bool:
    settings = get_flow_settings(mode)

    return bool(settings["enabled"] and settings["webhook_url"])


def not_configured_message(mode=MODE_HYPOTHESIS) -> str:
    mode = normalize_mode(mode)

    object_line = (
        "\nДля второго обработчика (опционально):\n"
        "KODA_FLOW_OBJECT_WEBHOOK_URL=http://127.0.0.1:<порт>/<путь>\n"
        if mode == MODE_HYPOTHESIS
        else ""
    )

    return (
        "Поток Koda Desktop не настроен. Добавьте в backend/.env:\n\n"
        "KODA_FLOW_WEBHOOK_URL=http://127.0.0.1:<порт>/<путь>\n"
        + object_line
        + "\nАдрес берётся из настроек Webhook-триггера потока после "
        "его активации (кнопка «Активировать» в редакторе потока). "
        "Необязательно: KODA_FLOW_TOKEN — токен проверки запроса, "
        "KODA_FLOW_TIMEOUT — секунды ожидания ответа (по умолчанию "
        "180), KODA_FLOW_ENABLED=0 — полностью выключить функцию. "
        "После сохранения .env перезапустите backend."
    )


def public_status() -> dict:
    hypothesis = get_flow_settings(MODE_HYPOTHESIS)
    object_mode = get_flow_settings(MODE_OBJECT)

    return {
        "configured": bool(
            hypothesis["enabled"] and hypothesis["webhook_url"]
        ),
        "enabled": hypothesis["enabled"],
        "webhook_url": hypothesis["webhook_url"] or None,
        "token_set": bool(hypothesis["token"]),
        "timeout": hypothesis["timeout"],
        "max_frames": hypothesis["max_frames"],
        "modes": {
            MODE_HYPOTHESIS: {
                "configured": is_configured(MODE_HYPOTHESIS),
                "webhook_url": hypothesis["webhook_url"] or None,
            },
            MODE_OBJECT: {
                "configured": is_configured(MODE_OBJECT),
                "webhook_url": object_mode["webhook_url"] or None,
                # object без своего адреса идёт в основной webhook:
                # поток должен сам разветвиться по полю mode.
                "separate_flow": not object_mode["fallback_to_shared"],
                "shared_fallback": object_mode["fallback_to_shared"],
            },
        },
        "message": (
            "Поток настроен."
            if is_configured(MODE_HYPOTHESIS)
            else not_configured_message(MODE_HYPOTHESIS)
        ),
    }
