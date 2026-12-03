"""HTTP-клиент webhook-триггера потока Koda Desktop.

Транспортный слой: собирает тело запроса, отправляет POST на
локальный адрес потока и разбирает ответ. Никакой гео-логики
и никаких выводов здесь нет — только сеть и формат.

Формы отправки кадров (поток может использовать любую):

- ``path``  — файл в папке проекта Koda (блок «Вложения» агента);
- ``url``   — наш же endpoint артефактов (блок «HTTP-запрос»);
- ``base64`` — data URL внутри тела (блок «Код»), если включено.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import urllib.error
import urllib.request
from pathlib import Path

from app.services.kodaFlowService.flowConfig import (
    get_flow_settings,
    is_configured,
    not_configured_message,
)


class FlowNotConfigured(RuntimeError):
    """Поток не настроен: нет адреса или функция выключена."""


class FlowServiceError(RuntimeError):
    """Поток ответил ошибкой, недоступен или вернул мусор."""


def _public_base_url() -> str:
    """Наш собственный базовый URL для ссылок на артефакты."""

    host = (os.getenv("KODA_FLOW_BACKEND_URL") or "").strip().rstrip("/")

    return host or "http://127.0.0.1:8000"


def build_payload(
    job_id: str,
    description: str,
    evidence: dict,
    frames: list[dict],
    *,
    include_base64: bool = False,
) -> dict:
    """Собрать тело webhook-запроса.

    ``frames`` — [{"timestamp", "artifact", "path", "mime"}];
    ``evidence`` — компактный отчёт стадий (текст, улики, дорога).
    """

    base = _public_base_url()

    items = []

    for index, frame in enumerate(frames, start=1):
        artifact = str(frame.get("artifact") or "")
        item = {
            "index": index,
            "timestamp": frame.get("timestamp"),
            "mime": frame.get("mime") or "image/jpeg",
            "artifact": artifact or None,
            "path": frame.get("path") or None,
            "url": (
                f"{base}/api/jobs/{job_id}/files/{artifact}"
                if artifact
                else None
            ),
        }

        if include_base64 and frame.get("bytes") is not None:
            encoded = base64.b64encode(frame["bytes"]).decode("ascii")
            item["data_url"] = f"data:{item['mime']};base64,{encoded}"

        items.append(item)

    return {
        "job_id": job_id,
        "description": str(description or "").strip(),
        "evidence": evidence if isinstance(evidence, dict) else {},
        "frames": items,
        "frame_count": len(items),
    }


def send_request(payload: dict) -> dict:
    """Отправить запрос в поток и вернуть разобранный ответ."""

    if not is_configured():
        raise FlowNotConfigured(not_configured_message())

    settings = get_flow_settings()
    url = settings["webhook_url"]

    headers = {"Content-Type": "application/json"}

    if settings["token"]:
        headers["Authorization"] = f"Bearer {settings['token']}"
        headers["X-Koda-Flow-Token"] = settings["token"]

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers=headers,
    )

    try:
        with urllib.request.urlopen(
            request,
            timeout=settings["timeout"],
        ) as response:
            raw = response.read().decode("utf-8", errors="replace")

    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")

        raise FlowServiceError(
            _friendly_http_error(error.code, detail),
            status=error.code,
        ) from None

    except urllib.error.URLError as error:
        raise FlowServiceError(
            "Нет связи с потоком Koda Desktop: "
            f"{error.reason}. Проверьте, что приложение открыто, "
            "поток активирован, а webhook-адрес совпадает "
            "с KODA_FLOW_WEBHOOK_URL."
        ) from None

    except (TimeoutError, socket.timeout):
        raise FlowServiceError(
            f"Поток не ответил за {settings['timeout']} с. "
            "Агентные шаги могут выполняться долго: уменьшите число "
            "кадров (KODA_FLOW_MAX_FRAMES) или увеличьте таймаут "
            "(KODA_FLOW_TIMEOUT)."
        ) from None

    return parse_response(raw)


def parse_response(raw: str) -> dict:
    """Разобрать ответ потока: JSON или текст с JSON-блоком."""

    text = (raw or "").strip()

    if not text:
        raise FlowServiceError(
            "Поток вернул пустой ответ. Убедитесь, что в конце цепи "
            "стоит блок «Ответ на webhook», а не «Результат»."
        )

    parsed = _try_json(text)

    if parsed is not None:
        return _unwrap(parsed)

    # Модель могла обернуть JSON в markdown-код или добавить пояснение.
    extracted = _extract_json_object(text)

    if extracted is not None:
        return _unwrap(extracted)

    raise FlowServiceError(
        "Ответ потока не является JSON: " + text[:400]
    )


def _try_json(text: str):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None


_FENCE = "```"


def _extract_json_object(text: str) -> dict | None:
    """Найти в тексте первый сбалансированный JSON-объект."""

    start = text.find("{")

    while start != -1:
        depth = 0
        in_string = False
        escaped = False

        for index in range(start, len(text)):
            char = text[index]

            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue

            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1

                if depth == 0:
                    candidate = _try_json(text[start:index + 1])

                    if isinstance(candidate, dict):
                        return candidate

                    break

        start = text.find("{", start + 1)

    return None


# Ключи, под которыми Koda Desktop может спрятать полезную нагрузку
# ответа: обёртки запуска, результата и записей блока.
_WRAPPER_KEYS = (
    "result",
    "results",
    "output",
    "outputs",
    "data",
    "records",
    "items",
    "payload",
    "response",
    "body",
)

# Ключи, по которым полезная нагрузка — список записей.
_RECORD_KEYS = ("json", "$json", "value")


def _unwrap(payload):
    """Достать словарь гипотез из возможных обёрток потока."""

    if isinstance(payload, str):
        parsed = _try_json(payload)

        if parsed is not None:
            return _unwrap(parsed)

        return {"raw_text": payload}

    if isinstance(payload, list):
        # Поток отдаёт записями: берём первую содержательную.
        for item in payload:
            if not isinstance(item, dict):
                continue

            # Запись может быть и самим ответом, и обёрткой над ним.
            if _looks_like_answer(item):
                return item

            inner = _pick_record(item)

            if inner:
                return inner

        return {"records": payload}

    if not isinstance(payload, dict):
        return {"raw": payload}

    inner = _pick_record(payload)

    return inner or payload


def _pick_record(payload: dict) -> dict | None:
    """Если словарь — обёртка запуска, вернуть его содержательную часть."""

    # Уже похоже на ответ гипотезатора — не разбираем дальше.
    if _looks_like_answer(payload):
        return None

    for key in _WRAPPER_KEYS:
        value = payload.get(key)

        if value is None:
            continue

        candidate = _unwrap(value)

        if isinstance(candidate, dict) and _looks_like_answer(candidate):
            return candidate

    for key in _RECORD_KEYS:
        value = payload.get(key)

        if isinstance(value, dict) and _looks_like_answer(value):
            return value

    return None


def _looks_like_answer(payload: dict) -> bool:
    """Есть ли в словаре поля нашего контракта гипотез."""

    markers = (
        "hypotheses",
        "candidates",
        "place_queries",
        "region_query",
        "latitude_band",
        "road_posts",
        "summary",
        "answer",
        "text",
    )

    return any(key in payload for key in markers)


def _friendly_http_error(status: int, detail: str) -> str:
    message = " ".join(str(detail or "").split())[:400]

    if status in {401, 403}:
        return (
            "Поток отклонил запрос по токену "
            f"({status}): {message}. Проверьте KODA_FLOW_TOKEN."
        )

    if status == 404:
        return (
            f"Webhook-адрес не найден (404): {message}. Поток, "
            "скорее всего, не активирован — адрес выдаётся только "
            "активному потоку."
        )

    if status == 413:
        return (
            f"Тело запроса слишком большое ({status}): {message}. "
            "Уменьшите KODA_FLOW_MAX_FRAMES или выключите base64."
        )

    if status == 408:
        return (
            f"Поток не успел обработать запрос ({status}): {message}. "
            "Увеличьте KODA_FLOW_TIMEOUT."
        )

    if status == 429:
        return (
            f"Лимит одновременных запусков потока исчерпан ({status}): "
            f"{message}. В потоке не больше двух блоков за запуск."
        )

    if status >= 500:
        return (
            f"Ошибка потока ({status}): {message}. Проверьте журнал "
            "запуска на вкладке «Запуски» — чаще всего блок «Агент» "
            "не уложился в схему ответа."
        )

    return f"Поток ответил ошибкой ({status}): {message}"


def copy_frames(
    frames: list[dict],
    storage,
    job_id: str,
    run_id: str,
) -> list[dict]:
    """Скопировать выбранные кадры в папку, доступную потоку.

    ``KODA_FLOW_ASSET_DIR`` — абсолютный путь внутри проекта
    Koda Desktop. Если переменная не задана, кадры остаются только
    в runs-папке задания и поток получит их по ``url``.
    """

    asset_dir = (os.getenv("KODA_FLOW_ASSET_DIR") or "").strip()

    if not asset_dir:
        return frames

    target = Path(asset_dir) / "koda-flow" / job_id / run_id

    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Папка проекта недоступна — деградируем к передаче по url.
        return frames

    result = []

    for index, frame in enumerate(frames, start=1):
        item = dict(frame)
        artifact = frame.get("artifact")

        if artifact:
            try:
                source = storage.resolve(artifact)
                name = f"frame_{index:02d}{source.suffix or '.jpg'}"
                destination = target / name
                destination.write_bytes(source.read_bytes())

                # Путь относительно корня проекта Koda — то, что
                # принимает блок вложений агента.
                item["path"] = str(
                    Path(asset_dir) / "koda-flow" / job_id / run_id / name
                )
            except (OSError, ValueError):
                item["path"] = None

        result.append(item)

    return result


__all__ = [
    "FlowNotConfigured",
    "FlowServiceError",
    "build_payload",
    "copy_frames",
    "parse_response",
    "send_request",
]
