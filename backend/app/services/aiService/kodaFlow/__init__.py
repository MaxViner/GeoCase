"""Интеграция с потоком Koda Desktop (Flows β).

Поток работает как локальный HTTP-сервер в режиме «вопрос-ответ»:
webhook-триггер принимает POST, блок «Агент» отвечает структурированным
JSON, блок «Ответ на webhook» возвращает его вызывающему.

Модули:
- flowConfig — настройки из backend/.env;
- client     — транспорт webhook + разбор ответа;
- prompt     — промпт и схема ответа для блока «Агент»;
- mapper     — ответ потока → overrides стадии map_localization;
- service    — сборка payload из задания и полный цикл вызова.
"""

from app.services.aiService.kodaFlow.flowConfig import (
    get_flow_settings,
    is_configured,
    not_configured_message,
    public_status,
)
from app.services.aiService.kodaFlow.mapper import map_answer
from app.services.aiService.kodaFlow.service import (
    FlowUnavailable,
    ask_flow,
    build_job_payload,
)


__all__ = [
    "FlowUnavailable",
    "ask_flow",
    "build_job_payload",
    "get_flow_settings",
    "is_configured",
    "map_answer",
    "not_configured_message",
    "public_status",
]
