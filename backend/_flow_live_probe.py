"""Один живой вызов потока Koda Desktop на реальном задании.

apply=False: карту не пересчитываем, задание не меняем — сначала
проверяем, что агентный процесс доживает до ответа и отдаёт JSON.
"""

import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

JOB_ID = "7f32c8426951421a8a23ae7fa65b3036"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services.aiService.kodaFlow.flowConfig import public_status  # noqa: E402

status = public_status()
print("настройки:", {
    key: status[key] for key in ("configured", "webhook_url", "token_set", "timeout")
})

os.environ["AI_API_PROVIDER"] = "koda"

client = TestClient(app)
started = time.time()
response = client.post(
    f"/api/jobs/{JOB_ID}/location-prompt/ask",
    json={"apply": False, "max_frames": 4},
)
elapsed = time.time() - started

print(f"\nHTTP {response.status_code} за {elapsed:.1f} с")
data = response.json()

if response.status_code >= 400:
    print("detail:", str(data)[:900])
else:
    print("mode:", data.get("mode"), "| status:", data.get("status"))
    print("гипотез:", len(data.get("hypotheses") or []))
    for item in (data.get("hypotheses") or [])[:6]:
        print(
            "  -", item.get("label", "")[:60],
            "| lat:", item.get("lat"), "| lon:", item.get("lon"),
            "| conf:", item.get("confidence"),
        )
    print("summary:", str(data.get("summary"))[:400])
    print("notes:", str(data.get("notes"))[:300])
    print("search_queries:", data.get("search_queries"))
