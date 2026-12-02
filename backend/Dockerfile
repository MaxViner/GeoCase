FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/data/hf \
    WHISPER_CACHE=/data/whisper

# ffmpeg — извлечение кадров/аудио.
# libgl1/libglib2.0-0 — на случай, если scenedetect подтянет
# обычный opencv-python вместо headless.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-heavy.txt ./

# Тяжёлые модели (torch/transformers/sahi) выключены по умолчанию:
# образ остаётся компактным. Включить: INSTALL_HEAVY=1 при сборке.
ARG INSTALL_HEAVY=0
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_HEAVY" = "1" ]; then \
        pip install --no-cache-dir -r requirements-heavy.txt; \
    fi

COPY app ./app

RUN mkdir -p /app/data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
