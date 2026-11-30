"""Core-слой: пайплайн, экзекьютор, сервисы анализа.

Модули этого слоя не импортируют FastAPI/uvicorn/starlette и не
знают о HTTP-транспорте. API-слой вызывает их через executor
(`app.api.endpoints` → `app.core.executor`) и отдаёт результат.
"""
