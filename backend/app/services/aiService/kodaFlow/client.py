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
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

from app.services.aiService.kodaFlow.flowConfig import (
    get_flow_settings,
    is_configured,
    not_configured_message,
)


class FlowNotConfigured(RuntimeError):
    """Поток не настроен: нет адреса или функция выключена."""


class FlowServiceError(RuntimeError):
    """Поток ответил ошибкой, недоступен или вернул мусор.

    ``status`` — HTTP-код ответа, когда он известен: по нему
    различают отклонённый токен (401), неактивный поток (404) и
    слишком большое тело (413).
    """

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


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
    """Отправить запрос в поток и вернуть разобранный ответ.

    Если поток ответил `{"accepted":true,"runId":"..."}` (агент не
    уложился в окно ожидания webhook), переключаемся в асинхронный
    режим: опрашиваем журнал запусков Koda Desktop на диске и ждём,
    пока статус запуска не станет `completed` или `error`.
    """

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

    # Асинхронный режим: если поток вернул 202 Accepted, извлекаем
    # runId и опрашиваем журнал запуска на диске.
    accepted = _try_json(raw)

    if isinstance(accepted, dict) and accepted.get("accepted"):
        run_id = accepted.get("runId")

        if run_id:
            return _poll_run_result(
                url,
                run_id,
                timeout=settings["timeout"],
            )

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


def _relative_to(root: Path, target: Path) -> str | None:
    """Путь ``target`` относительно ``root``, если он внутри него."""

    try:
        rel = target.resolve().relative_to(root)
    except (OSError, ValueError):
        return None

    if str(rel) in {"", "."}:
        return None

    # Прямые слеши: путь попадает в JSON и в выражения блоков потока.
    return rel.as_posix()


def copy_frames(
    frames: list[dict],
    storage,
    job_id: str,
    run_id: str,
) -> list[dict]:
    """Положить в ``frames[i].path`` путь, понятный блоку вложений.

    ``KODA_FLOW_ASSET_DIR`` — корень проекта, который выбран в шапке
    редактора потока. Файловые блоки и вложения агента не выходят за
    его пределы, поэтому путь всегда отдаётся относительно него.

    Два режима, переменная одна:

    1. Кадры **уже внутри** проекта (обычно проект = ``backend/data``):
       копирование не нужно, путь плавающий сам —
       ``<job_id>/runs/<run_id>/frames/frame_x.jpg``, потому что у
       каждого задания своя папка.
    2. Кадры **снаружи** проекта: копируем в
       ``<asset_dir>/koda-flow/<job_id>/<run_id>/`` — плавающий хвост
       добавляем мы.

    Если переменная не задана, кадры остаются только в runs-папке
    задания и поток получит их по ``url``.
    """

    asset_dir = (os.getenv("KODA_FLOW_ASSET_DIR") or "").strip()

    if not asset_dir:
        return frames

    try:
        root = Path(asset_dir).resolve()
    except OSError:
        return frames

    sources = []

    for frame in frames:
        artifact = frame.get("artifact")

        try:
            sources.append(storage.resolve(artifact) if artifact else None)
        except (OSError, ValueError):
            sources.append(None)

    # Режим 1: файлы на месте — только считаем относительные пути.
    inside = [_relative_to(root, src) if src else None for src in sources]

    if sources and all(path for path in inside):
        return [
            dict(frame, path=path)
            for frame, path in zip(frames, inside)
        ]

    # Режим 2: копируем в проект; папка задания даёт плавающий хвост.
    target = root / "koda-flow" / job_id / run_id

    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Папка проекта недоступна — деградируем к передаче по url.
        return frames

    result = []

    for index, (frame, source) in enumerate(zip(frames, sources), start=1):
        item = dict(frame)

        if source is not None:
            try:
                name = f"frame_{index:02d}{source.suffix or '.jpg'}"
                (target / name).write_bytes(source.read_bytes())
                item["path"] = _relative_to(root, target / name)
            except (OSError, ValueError):
                item["path"] = None

        result.append(item)

    return result


# ─────────────────────── асинхронный опрос ───────────────────────

_FLOW_RUNS_DIR = Path(
    os.environ.get("APPDATA", "")
) / "koda-app" / "flows" / "runs"

_FLOW_OUTPUTS_DIR = Path(
    os.environ.get("APPDATA", "")
) / "koda-app" / "flows" / "outputs"


def _poll_run_result(
    webhook_url: str,
    run_id: str,
    *,
    timeout: int = 180,
    poll_interval: float = 1.0,
) -> dict:
    """Опросить журнал запусков Koda Desktop, пока агент не ответит.

    Работает в двух режимах:
    1. `runs/<run_id>.json` — статус запуска и лог блоков.
    2. `outputs/<run_id>/<node_id>.json` — выходные данные блоков.

    Возвращает JSON-ответ блока «Ответ на webhook» или бросает
    FlowServiceError, если поток завершился с ошибкой.
    """

    deadline = time.time() + timeout

    while time.time() < deadline:
        # 1. Проверяем статус запуска.
        # Структура: runs/<flow_id>/<run_id>.json
        run = _find_run_file(run_id)

        if run is not None:
            status = str(run.get("status") or "")
            error = str(run.get("error") or "")

            if status == "completed":
                # Запуск завершён — ищем выход webhook-блока
                answer = _extract_webhook_output(run_id)
                if answer is not None:
                    return _unwrap(answer)
                # completed, но нет webhook-ответа — возможно,
                # поток завершился без блока «Ответ на webhook»
                return {"raw_status": "completed", "raw_error": error or None}

            if status == "error":
                raise FlowServiceError(
                    f"Поток завершён с ошибкой: {error[:500]}"
                )

        # 2. Проверяем outputs — там лежит результат каждого блока
        answer = _extract_webhook_output(run_id)
        if answer is not None:
            return _unwrap(answer)

        time.sleep(poll_interval)

    raise FlowServiceError(
        f"Поток не ответил за {timeout} с (runId={run_id}). "
        "Агентный шаг мог не уложиться в лимит или поток завершился "
        "ошибкой. Проверьте журнал запусков в Koda Desktop."
    )


def _find_run_file(run_id: str) -> dict | None:
    """Найти и прочитать журнал запуска: runs/<flow_id>/<run_id>.json."""

    for flow_dir in _FLOW_RUNS_DIR.iterdir():
        if not flow_dir.is_dir():
            continue

        run_file = flow_dir / f"{run_id}.json"

        if run_file.exists():
            try:
                return json.loads(run_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return None

    return None


def _extract_webhook_output(run_id: str) -> dict | None:
    """Извлечь ответ webhook-блока из `outputs/<run_id>/*.json`.

    Возвращает полезную нагрузку, если блок «Ответ на webhook»
    (или сам триггер) сохранил результат.
    """

    outputs_dir = _FLOW_OUTPUTS_DIR / run_id

    if not outputs_dir.exists():
        return None

    try:
        for node_file in outputs_dir.iterdir():
            if not node_file.is_file():
                continue

            try:
                node_data = json.loads(
                    node_file.read_text(encoding="utf-8")
                )
            except (json.JSONDecodeError, OSError):
                continue

            # Структура: {runId, nodeId, input, outputs: {main: [...]}}
            outputs = node_data.get("outputs") or {}
            main_outputs = outputs.get("main") or []

            for main_out in main_outputs:
                json_data = main_out.get("json") or {}

                # Проверяем, это не просто переданные входные данные
                if "status" in json_data:
                    # Это ответ блока «Ответ на webhook»
                    body = json_data.get("body") or json_data.get("bodyText")
                    if body is not None:
                        return body

                # Проверяем, это не webhook-триггер с телом
                if "body" in json_data and json_data.get("body"):
                    body = json_data["body"]
                    # Если тело содержит гипотезы — это результат агента
                    if isinstance(body, dict) and (
                        "hypotheses" in body or "candidates" in body
                    ):
                        return body

    except OSError:
        pass

    return None


__all__ = [
    "FlowNotConfigured",
    "FlowServiceError",
    "build_payload",
    "copy_frames",
    "parse_response",
    "send_request",
]
