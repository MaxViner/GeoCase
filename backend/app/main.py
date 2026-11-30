"""Точка входа backend-сервера.

Запускает FastAPI-приложение через uvicorn на 127.0.0.1:8000.
Использование: python -m app.main.
"""

import uvicorn

from app.api.server import appServer


# ASGI-объект для `uvicorn app.main:app` (Docker и внешние запуски).
app = appServer


def main() -> None:
    uvicorn.run(
        "app.api.server:appServer",
        host="127.0.0.1",
        port=8000,
        reload=False,
    )


if __name__ == "__main__":
    main()