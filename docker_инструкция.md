# Docker-инструкция для teamwork_tver
Сохранено: 28.11.2026 · от Алисы AI

> **Статус: реализовано.** В репозитории есть `backend/Dockerfile`,
> `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`,
> `.dockerignore` (корень + `backend/` + `frontend/`), `.env.example`.
> Базовый образ ставит только `backend/requirements.txt`; тяжёлые
> `torch`/`transformers`/`sahi` вынесены в `backend/requirements-heavy.txt`
> и включаются сборкой с `INSTALL_HEAVY=1`. Загруженные видео и артефакты
> живут в `backend/data` → в compose это `./data:/app/data`; отдельный
> `./videos` не нужен. Проверка без Docker: backend-тесты и `npm run build`
> зелёные; сам `docker build` в этом окружении не запускался (Docker не
> установлен).

## ЧТО СДЕЛАТЬ ПЕРЕД ПЕРВОЙ СБОРКОЙ (в порядке)

1. Проверить, нужны ли тяжёлые пакеты.
   «Grepp'нуть» = найти в коде упоминания пакета. В PowerShell это делает Select-String.
   Открыть терминал в папке backend и выполнить:

       Select-String -Path .\app\*.py -Pattern "easyocr","torch","transformers" -Recurse

   - Если found строки с easyocr / torch / transformers — посмотреть, используются ли они
     на самом деле (import ... в работающем коде).
   - Если easyocr нигде не импортируется или легко заменяется — из requirements.txt
     УДАЛИТЬ easyocr, torch, transformers и добавить: rapidocr-onnxruntime
   - Если torch/transformers реально нужны — перенести их в отдельный файл
     requirements-heavy.txt (в образ не пойдут, сэкономим 2-3 ГБ).

2. В requirements.txt заменить строку:
       opencv-python
   на:
       opencv-python-headless
   (в контейнере без экрана обычный cv2 может не импортироваться; API одинаковый)

3. Зафиксировать версии: pip freeze > requirements.txt (после чистки, когда всё работает)

4. Проверить точку входа бэкенда: как запускается сервер?
   Если файл app/main.py содержит объект app — команда в Dockerfile верна:
       uvicorn app.main:app --host 0.0.0.0 --port 8000

5. Убедиться, что в FastAPI есть эндпоинт /health (если нет — добавить простой:
   @app.get("/health") -> {"status": "ok"}) — healthcheck в compose его использует.

6. Убедиться, что в репозитории есть package-lock.json (для npm ci).
   Если нет: локально npm install, закоммитить package-lock.json.

## ФАЙЛЫ ДЛЯ СОЗДАНИЯ

--- backend/Dockerfile ---
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/data/hf \
    WHISPER_CACHE=/data/whisper

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

--- frontend/Dockerfile ---
FROM node:20-slim AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

--- frontend/nginx.conf ---
server {
    listen 80;
    location / { root /usr/share/nginx/html; try_files $uri $uri/ /index.html; }
    location /api/ {
        proxy_pass http://backend:8000;
        proxy_read_timeout 600s;
        client_max_body_size 2G;
    }
}

--- docker-compose.yml (в корень проекта) ---
services:
  backend:
    build: ./backend
    ports: ["8000:8000"]
    env_file: .env
    environment:
      - OVERPASS_URLS=https://overpass.kumi.systems/api/interpreter,https://overpass-api.de/api/interpreter
    volumes:
      - ./data:/app/data
      - ./videos:/app/videos
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
      interval: 30s
      retries: 3

  frontend:
    build: ./frontend
    ports: ["80:80"]
    depends_on:
      backend:
        condition: service_healthy

--- .dockerignore (в корень проекта) ---
.venv/
.pytest_cache/
__pycache__/
data/
videos/
tests/
scripts/
_inspect.py
_inspect2.py
_report_check.py
_stage_check.py
.git
.env
node_modules/

## ЗАПУСК

    docker compose up --build

Первый билд качает пакеты (пойдёт 10-20 мин). Повторные — из кэша, быстро.

## ГОТОВЫЕ ОБРАЗЫ (GHCR)

При push в `main` GitHub Actions собирает и публикует образы:

- `ghcr.io/maxviner/teamwork_twer/backend:latest`
- `ghcr.io/maxviner/teamwork_twer/frontend:latest`

На другом железе Docker-сборка не нужна:

    docker login ghcr.io -u <github-user> -p <token с read:packages>
    docker compose -f docker-compose.prod.yml pull
    docker compose -f docker-compose.prod.yml up -d

Если пакеты в настройках GitHub сделаны публичными, `docker login` не нужен.
Тяжёлые модели (torch/transformers/sahi) в опубликованный образ не входят;
для полного визуального анализа соберите образ локально с `INSTALL_HEAVY=1`.


## ПОЧЕМУ ЧИСТИТЬ ЗАВИСИМОСТИ

С torch + easyocr + transformers образ выходит 3-4 ГБ и качается часами.
Без них — 700-900 МБ. На слабом железе это условие работоспособности, не косметика.

## ПОДВОДНЫЕ КАМНИ

- onnxruntime ставить CPU-версию (не onnxruntime-gpu — GPU нет).
- Кэши (OSM, помнирод, OCR) живут в маунте ./data:/app/data — переживают пересборку.
- Фоновые задачи (ghost-слой) должны писать статус в /app/data, а не в память процесса,
  иначе рестарт контейнера потеряет прогресс.
- --workers 1: тяжёлые этапы и так грузят CPU, несколько воркеров на слабом железе вредят.
