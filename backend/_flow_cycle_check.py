"""Проверка полного цикла «спросить AI про место» на моке потока.

Цель: подтвердить, что цепочка
    POST /api/jobs/{id}/location-prompt/ask
      → build_job_payload (кадры + улики)
      → webhook потока Koda Desktop
      → map_answer (гипотезы → overrides)
      → recompute (точка/область на карте)
работает целиком, когда адрес и токен совпадают.

Настоящий поток Koda Desktop недоступен (включена проверка bearer,
секрет известен только владельцу), поэтому вместо него поднимается
локальный мок с тем же контрактом ответа. Задание восстанавливается
из бэкапа, артефакты прогона удаляются.

Второй прогон имитирует режим «отвечать сразу» (webhook отдаёт 202 с
пустым телом) — так видно, чем грозит respond="ack" в блоке Webhook.
"""

import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

JOB_ID = "7f32c8426951421a8a23ae7fa65b3036"
TOKEN = "test-token"
PORT = 8099
DATA = BACKEND / "data" / JOB_ID

# Ответ в контракте prompt.SCHEMA (то же, что вернёт блок «Агент»).
ANSWER = {
    "summary": (
        "Кадры сняты на автодороге с км-столбом 45, холмистый рельеф, "
        "смешанный лес, следы влажной низины у дороги."
    ),
    "hypotheses": [
        {
            "label": "Автодорога Р-132, 45 км",
            "lat": 55.75,
            "lon": 37.95,
            "confidence": 0.82,
            "group": "infra",
            "reason": "км-столб читаем в кадре 2, тип signage как на федеральных трассах",
            "next_check": "сверить нумерацию км-столбов Р-132",
        },
        {
            "label": "Низина с берёзово-сосновым лесом",
            "confidence": 0.45,
            "group": "landscape",
            "reason": "мокрая обочина, торфяная растительность",
        },
    ],
    "place_queries": [{"text": "Р-132"}, {"text": "Нахабино"}],
    "region_query": {"text": "Московская область", "confidence": 0.6},
    "road_posts": [{"road_ref": "Р-132", "km": 45, "confidence": 0.8}],
    "latitude_band": [55.4, 30.0, 56.4, 40.0],
    "country": {"code": "RU", "name": "Россия", "score": 0.9},
    "landscape": ["road", "forest", "wetland"],
    "search_queries": ["Р-132 45 км км-столб", "Нахабино низина"],
    "conflicts": ["км-столб указывает севернее, растительность — южнее"],
    "confidence_note": "координатыCandidate не сверены со справочником",
}

received = []


class MockFlow(BaseHTTPRequestHandler):
    """Мок webhook-триггера: проверяет bearer и отвечает по контракту."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)

        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = {"_raw": raw[:200].decode("latin-1")}

        received.append({"path": self.path, "body": body})

        auth = self.headers.get("Authorization") or ""

        if auth != f"Bearer {TOKEN}":
            payload = json.dumps({"error": "Неверный токен."}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if self.path.endswith("/ack"):
            # Режим «отвечать сразу»: тело пустое, результата нет.
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        payload = json.dumps(ANSWER, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> int:
    backup = BACKEND / "_flow_cycle_job_backup.json"
    shutil.copy2(DATA / "job.json", backup)
    runs_before = {p.name for p in (DATA / "runs").glob("*")}

    server = HTTPServer(("127.0.0.1", PORT), MockFlow)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        from fastapi.testclient import TestClient

        from app.main import app

        # env ставим ПОСЛЕ импорта: aiConfig поднимает backend/.env
        # поверх os.environ при импорте.
        os.environ["KODA_FLOW_WEBHOOK_URL"] = (
            f"http://127.0.0.1:{PORT}/webhook/d83e0259-mock/event"
        )
        os.environ["KODA_FLOW_TOKEN"] = TOKEN
        os.environ["KODA_FLOW_ENABLED"] = "1"
        os.environ["KODA_FLOW_MAX_FRAMES"] = "2"
        os.environ["KODA_FLOW_TIMEOUT"] = "90"
        os.environ["KODA_FLOW_BACKEND_URL"] = "http://127.0.0.1:8000"
        os.environ["AI_API_PROVIDER"] = "koda"

        client = TestClient(app)

        print("=== 1. Обычный прогон (поток отвечает JSON)")
        first = client.post(
            f"/api/jobs/{JOB_ID}/location-prompt/ask",
            json={"apply": True, "use_network": False, "max_frames": 2},
        )
        show(first)

        print("\n=== 2. Ответ потока пустой (respond=ack)")
        os.environ["KODA_FLOW_WEBHOOK_URL"] = (
            f"http://127.0.0.1:{PORT}/webhook/d83e0259-mock/ack"
        )
        second = client.post(
            f"/api/jobs/{JOB_ID}/location-prompt/ask",
            json={"apply": False, "max_frames": 1},
        )
        show(second)

        print("\n=== 3. Несоответствие токена")
        os.environ["KODA_FLOW_TOKEN"] = "wrong-token"
        third = client.post(
            f"/api/jobs/{JOB_ID}/location-prompt/ask",
            json={"apply": False, "max_frames": 1},
        )
        show(third)

        print("\n=== Что получил мок (кадры и улики в теле запроса)")
        for item in received:
            body = item["body"]
            print(
                " path:", item["path"],
                "| frame_count:", body.get("frame_count"),
                "| описание:", str(body.get("description"))[:60],
            )
            for frame in (body.get("frames") or [])[:2]:
                print(
                    "   кадр:", frame.get("timestamp"),
                    "| path:", frame.get("path"),
                    "| url:", str(frame.get("url"))[:70],
                )
            evidence = body.get("evidence") or {}
            print("   evidence keys:", sorted(evidence)[:12])

        new_runs = sorted(
            {p.name for p in (DATA / "runs").glob("*")} - runs_before
        )
        print("\n=== Новые runs-папки прогона:", new_runs)

        for name in new_runs:
            artifact = DATA / "runs" / name / "koda_flow.json"
            if artifact.exists():
                print(" артефакт:", artifact.relative_to(BACKEND),
                      artifact.stat().st_size, "байт")

        # ── откат: данные задания не должны измениться ──
        shutil.copy2(backup, DATA / "job.json")
        backup.unlink()
        for name in new_runs:
            shutil.rmtree(DATA / "runs" / name, ignore_errors=True)
        print("\n=== job.json восстановлен, артефакты удалены")
        return 0

    finally:
        server.shutdown()


def show(response) -> None:
    print(" HTTP", response.status_code)
    try:
        data = response.json()
    except ValueError:
        print(" тело:", response.text[:400])
        return

    if response.status_code >= 400:
        print(" detail:", str(data)[:500])
        return

    print(" mode:", data.get("mode"), "| provider:", data.get("provider"),
          "| status:", data.get("status"))
    print(" гипотез:", len(data.get("hypotheses") or []),
          "| applied:", data.get("applied"))
    for hypothesis in (data.get("hypotheses") or [])[:4]:
        print(
            "  -", hypothesis.get("id"), hypothesis.get("label")[:48],
            "| lat:", hypothesis.get("lat"), "| lon:", hypothesis.get("lon"),
            "| r:", hypothesis.get("radius_km"),
            "| conf:", hypothesis.get("confidence"),
        )
    resolution = data.get("resolution") or {}
    print(" resolution:", str(resolution)[:220])
    print(" candidates:", len(data.get("candidates") or []))
    search = data.get("map_search") or {}
    print(" map_search keys:", sorted(search)[:12])
    print(" prompt len:", len(data.get("prompt") or ""))


if __name__ == "__main__":
    raise SystemExit(main())
