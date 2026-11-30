"""HTTP-запросы с ретраями, бэкоффом и failover-списком URL.

Одна точка для Overpass, Nominatim и загрузки HTML: одинаковый
User-Agent, таймауты и поведение при ошибках.
"""

from __future__ import annotations

import time

import requests


DEFAULT_HEADERS = {
    "User-Agent": (
        "video-service/1.0 (local video evidence; "
        "contact: local-user)"
    )
}

DEFAULT_ATTEMPTS = 2
DEFAULT_BACKOFF = 1.5


class HttpError(RuntimeError):
    """Ни один URL не ответил успешно."""


def _urls(urls) -> list[str]:
    if isinstance(urls, str):
        return [urls]

    return [str(url) for url in urls]


def _request(
    urls,
    *,
    method: str,
    params=None,
    data=None,
    timeout: float,
    attempts: int,
    backoff: float,
    headers=None,
):
    errors: list[str] = []
    merged = {**DEFAULT_HEADERS, **(headers or {})}

    for url in _urls(urls):
        for attempt in range(max(1, attempts)):
            try:
                response = requests.request(
                    method,
                    url,
                    params=params,
                    data=data,
                    headers=merged,
                    timeout=timeout,
                )

                if response.status_code == 200:
                    return response

                errors.append(f"{url}: HTTP {response.status_code}")
            except Exception as error:  # noqa: BLE001
                errors.append(f"{url}: {error}")

            if attempt + 1 < attempts and backoff > 0:
                time.sleep(backoff * (attempt + 1))

    raise HttpError("; ".join(errors) or "нет ответа")


def request_json(
    urls,
    *,
    method: str = "GET",
    params=None,
    data=None,
    timeout: float = 30,
    attempts: int = DEFAULT_ATTEMPTS,
    backoff: float = DEFAULT_BACKOFF,
    headers=None,
) -> dict:
    response = _request(
        urls,
        method=method,
        params=params,
        data=data,
        timeout=timeout,
        attempts=attempts,
        backoff=backoff,
        headers=headers,
    )

    try:
        return response.json()

    except ValueError as error:
        raise HttpError(f"ответ не JSON: {error}") from error


def request_text(
    urls,
    *,
    method: str = "GET",
    params=None,
    data=None,
    timeout: float = 30,
    attempts: int = DEFAULT_ATTEMPTS,
    backoff: float = DEFAULT_BACKOFF,
    headers=None,
    min_length: int = 0,
) -> str:
    response = _request(
        urls,
        method=method,
        params=params,
        data=data,
        timeout=timeout,
        attempts=attempts,
        backoff=backoff,
        headers=headers,
    )

    text = response.text

    if len(text) < min_length:
        raise HttpError(
            f"слишком короткий ответ: {len(text)} < {min_length}"
        )

    return text


__all__ = [
    "DEFAULT_ATTEMPTS",
    "DEFAULT_BACKOFF",
    "DEFAULT_HEADERS",
    "HttpError",
    "request_json",
    "request_text",
]
