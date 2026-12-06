"""Тестовые AI endpoints."""


import json
import os

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    UploadFile,
)

from pydantic import BaseModel


from app.services.aiService import client as ai_client
from app.services.aiService import aiConfig as ai_config


router = APIRouter(prefix="/api")


# Метки провайдеров для фронтенда
PROVIDER_LABELS = {
    "zveno": "Zveno AI · бесплатно",
    "routerapi": "RouterAPI · платно",
    "koda": "Koda Desktop · локально",
}



class DevChatRequest(BaseModel):
    message: str
    web_search: bool = False
    system: str | None = None



@router.get("/ai/status")
def ai_status():
    return ai_client.public_status()


class AiSelectRequest(BaseModel):
    provider: str
    model: str | None = None


@router.get("/ai/providers")
def ai_providers():
    """Список провайдеров и моделей для выбора на фронтенде."""
    return {
        "providers": ai_client.available_providers(),
        "labels": PROVIDER_LABELS,
    }


@router.post("/ai/select")
def ai_select(request: AiSelectRequest):
    """Переключить провайдера и модель.

    Выбор применяется сразу (через переменные окружения процесса)
    и сохраняется в backend/.env, чтобы пережить перезапуск.
    """
    from app.services.aiService.aiConfig import get_provider_settings

    provider = (request.provider or "").strip().lower()

    # Особый случай: "koda" — это локальный Koda Desktop (Flows β).
    # Он не требует API-ключа, поэтому проверку ключа пропускаем.
    if provider == "koda":
        settings = {
            "provider": "koda",
            "protocol": "koda",
            "base_url": "koda-flow",
            "timeout": 180,
            "model": "koda-flow",
            "chat_model": "koda-flow",
            "vision_model": "koda-flow",
        }
        _apply_to_environ(settings)
        _save_env_selection(settings)
        # Включаем поток в .env (флаг отдельный от AI_*).
        _set_env_value("KODA_FLOW_ENABLED", "1")

        return {
            "provider": settings["provider"],
            "model": settings["model"],
            "base_url": settings["base_url"],
            "configured": True,
        }

    settings = get_provider_settings(provider, request.model)

    if not settings.get("api_key"):
        raise HTTPException(
            400,
            f"Нет ключа для провайдера {request.provider}. "
            "Проверьте переменную окружения в backend/.env.",
        )

    _apply_to_environ(settings)
    _save_env_selection(settings)
    _set_env_value("KODA_FLOW_ENABLED", "0")

    return {
        "provider": settings["provider"],
        "model": settings["model"],
        "base_url": settings["base_url"],
        "configured": True,
    }


def _set_env_value(key: str, value: str) -> None:
    """Записать одну переменную в os.environ и backend/.env."""

    os.environ[key] = value

    env_file = ai_config.ENV_FILE

    if not env_file.is_file():
        return

    lines = env_file.read_text(encoding="utf-8").splitlines()
    found = False
    result: list[str] = []

    for line in lines:
        stripped = line.strip()

        if stripped and not stripped.startswith("#"):
            name = stripped.split("=", 1)[0].strip()

            if name == key:
                result.append(f"{key}={value}")
                found = True
                continue

        result.append(line)

    if not found:
        if result and result[-1].strip():
            result.append("")
        result.append(f"{key}={value}")

    env_file.write_text("\n".join(result) + "\n", encoding="utf-8")


# Ключевые переменные, которые переписывает выбор на фронтенде.
# KODA_FLOW_ENABLED не здесь: он ставится отдельно (_set_env_value),
# потому что относится к потоку, а не к AI-провайдеру.
_ENV_KEYS = (
    "AI_API_PROVIDER",
    "AI_API_PROTOCOL",
    "AI_API_BASE_URL",
    "AI_API_TIMEOUT",
    "AI_API_MODEL",
    "AI_CHAT_MODEL",
    "AI_VISION_MODEL",
)


def _apply_to_environ(settings: dict) -> None:
    """Перезаписать переменные окружения текущего процесса."""

    os.environ["AI_API_PROVIDER"] = settings["provider"]
    os.environ["AI_API_PROTOCOL"] = settings["protocol"]
    os.environ["AI_API_BASE_URL"] = settings["base_url"]
    os.environ["AI_API_TIMEOUT"] = str(settings["timeout"])
    os.environ["AI_API_MODEL"] = settings["model"]
    os.environ["AI_CHAT_MODEL"] = settings["chat_model"]
    os.environ["AI_VISION_MODEL"] = settings["vision_model"]


def _save_env_selection(settings: dict) -> None:
    """Обновить строки настроек в backend/.env, не трогая ключи."""

    env_file = ai_config.ENV_FILE

    if not env_file.is_file():
        return

    values = {
        "AI_API_PROVIDER": settings["provider"],
        "AI_API_PROTOCOL": settings["protocol"],
        "AI_API_BASE_URL": settings["base_url"],
        "AI_API_TIMEOUT": str(settings["timeout"]),
        "AI_API_MODEL": settings["model"],
        "AI_CHAT_MODEL": settings["chat_model"],
        "AI_VISION_MODEL": settings["vision_model"],
    }

    lines = env_file.read_text(encoding="utf-8").splitlines()
    seen: set[str] = set()
    result: list[str] = []

    for line in lines:
        stripped = line.strip()

        if not stripped or stripped.startswith("#"):
            result.append(line)
            continue

        key = stripped.split("=", 1)[0].strip()

        if key in values:
            result.append(f"{key}={values[key]}")
            seen.add(key)
            continue

        result.append(line)

    # Ключи, которых в файле не было, дописываем в конец.
    missing = [key for key in _ENV_KEYS if key not in seen]

    if missing:
        if result and result[-1].strip():
            result.append("")

        for key in missing:
            result.append(f"{key}={values[key]}")

    env_file.write_text("\n".join(result) + "\n", encoding="utf-8")



@router.post("/dev/vision/describe")
async def dev_vision_describe(
    file: UploadFile = File(...),
    prompt: str = Form(""),
):
    allowed = {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/heic",
        "image/heif",
    }


    mime_type = (
        file.content_type or "image/jpeg"
    ).lower()


    if mime_type not in allowed:
        raise HTTPException(
            400,
            "Поддерживаются изображения JPEG, PNG, "
            "WebP и HEIC/HEIF.",
        )


    image_bytes = await file.read()


    if not image_bytes:
        raise HTTPException(
            400,
            "Файл изображения пустой.",
        )


    if len(image_bytes) > 15 * 1024 * 1024:
        raise HTTPException(
            413,
            "Максимальный размер изображения — 15 МБ.",
        )


    if not ai_client.is_configured():
        raise HTTPException(
            503,
            ai_client.not_configured_message(),
        )


    user_prompt = prompt.strip() or (
        "Проанализируй изображение для геолокационного поиска. "
        "Верни JSON со следующими полями: "
        "short_description, detailed_description, "
        "main_objects, visible_text, location_clues, "
        "likely_place_types, search_queries, warnings."
    )


    try:
        result = ai_client.describe_image(
            image_bytes=image_bytes,
            mime_type=mime_type,
            prompt=user_prompt,
            json_mode=True,
        )


    except ai_client.AiNotConfigured as error:
        raise HTTPException(
            503,
            str(error),
        ) from None


    except ai_client.AiServiceError as error:
        raise HTTPException(
            502,
            str(error),
        ) from None


    except Exception as error:
        raise HTTPException(
            500,
            "Не удалось проанализировать изображение: "
            f"{str(error)[:500]}",
        ) from None


    parsed = _safe_json(
        result.get("text", ""),
    )


    return {
        "provider": result.get("provider"),
        "model": result.get("model"),
        "analysis": parsed or result.get("text"),
        "raw_text": result.get("text"),
        "sources": result.get("sources", []),
        "search_queries": result.get(
            "search_queries",
            [],
        ),
    }



@router.post("/dev/ai/chat")
def dev_ai_chat(
    request: DevChatRequest,
):
    message = request.message.strip()


    if not message:
        raise HTTPException(
            400,
            "Сообщение пустое.",
        )


    if not ai_client.is_configured():
        raise HTTPException(
            503,
            ai_client.not_configured_message(),
        )


    system = request.system or (
        "Ты — аккуратный аналитический ассистент. "
        "Отвечай по-русски, ясно и по существу. "
        "Если информации недостаточно, прямо скажи об этом."
    )


    try:
        result = ai_client.generate_text(
            prompt=message,
            system=system,
            web_search=request.web_search,
        )


    except ai_client.AiNotConfigured as error:
        raise HTTPException(
            503,
            str(error),
        ) from None


    except ai_client.AiServiceError as error:
        raise HTTPException(
            502,
            str(error),
        ) from None


    except Exception as error:
        raise HTTPException(
            500,
            "Не удалось получить ответ AI: "
            f"{str(error)[:500]}",
        ) from None


    return {
        "provider": result.get("provider"),
        "model": result.get("model"),
        "answer": result.get("text"),
        "sources": result.get("sources", []),
        "search_queries": result.get(
            "search_queries",
            [],
        ),
    }



def _safe_json(text: str):
    try:
        value = json.loads(text)


        return (
            value
            if isinstance(value, dict)
            else None
        )


    except (
        json.JSONDecodeError,
        TypeError,
    ):
        return None