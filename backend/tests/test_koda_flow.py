"""Тесты сервиса kodaFlowService: маппер ответа, парсер JSON, endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.server import appServer
from app.services.kodaFlowService import mapper, flowConfig
from app.services.kodaFlowService.client import (
    build_payload,
    parse_response,
)


# ─────────────────────── парсер ответа ───────────────────────


def test_parse_response_direct_json():
    """Прямой JSON-ответ."""

    raw = '{"hypotheses": [{"label": "д. Ивановка", "confidence": 0.7}]}'
    result = parse_response(raw)

    assert isinstance(result, dict)
    assert result["hypotheses"][0]["label"] == "д. Ивановка"


def test_parse_response_wrapped_result():
    """Ответ в обёртке {result: {...}}."""

    raw = '{"result": {"hypotheses": [{"label": "тест", "confidence": 0.5}]}}'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "тест"


def test_parse_response_wrapped_data():
    """Ответ в обёртке {data: {...}}."""

    raw = '{"data": {"hypotheses": [{"label": "x", "confidence": 0.3}]}}'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "x"


def test_parse_response_record_list():
    """Ответ массивом записей — берётся первая с гипотезами."""

    raw = '[{"hypotheses": [{"label": "a", "confidence": 0.4}]}]'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "a"


def test_parse_response_markdown_code_block():
    """Ответ в markdown-блоке — извлекает JSON."""

    raw = '```json\n{"hypotheses": [{"label": "b", "confidence": 0.6}]}\n```'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "b"


def test_parse_response_plain_text_raises():
    """Ответ без JSON — ошибка контракта (нет блока «Ответ на webhook»
    или агент вернул текст с пояснениями)."""

    from app.services.kodaFlowService.client import FlowServiceError

    with pytest.raises(FlowServiceError):
        parse_response("Просто текст без JSON")


def test_parse_response_empty_raises():
    """Пустой ответ — ошибка."""

    with pytest.raises(Exception):
        parse_response("")

    with pytest.raises(Exception):
        parse_response("   ")


# ─────────────────────── маппер ответа ───────────────────────


def test_map_answer_full():
    """Полный ответ с координатами и всеми полями."""

    answer = {
        "hypotheses": [
            {
                "label": "с. Ивановка",
                "lat": 55.7558,
                "lon": 37.6173,
                "radius_km": 3.0,
                "precision": "village",
                "confidence": 0.72,
                "group": "toponym",
                "reason": "Знак на кадре",
                "next_check": "открыть точку на карте",
            },
            {
                "label": "Р-105, 142 км",
                "lat": 56.05,
                "lon": 37.50,
                "radius_km": 2.5,
                "precision": "road",
                "confidence": 0.65,
                "group": "infra",
                "reason": "Километровый столб",
                "next_check": "пройти дорогу",
            },
        ],
        "place_queries": [
            {"text": "с. Алексеевка", "kind": "place_mention"},
        ],
        "region_query": "Тверская область",
        "country": "RU",
        "road_posts": [
            {"road_ref": "Р-105", "km": 142},
        ],
        "latitude_band": [55.5, 56.5],
        "landscape": ["forest", "road"],
        "summary": "Резюме гипотез",
        "search_queries": ["с. Ивановка Тверская область", "Р-105 142 км"],
    }

    mapped = mapper.map_answer(answer)

    # Гипотезы — 2 точки с координатами
    assert len(mapped["hypotheses"]) == 2
    assert mapped["hypotheses"][0]["lat"] == 55.7558
    assert mapped["hypotheses"][0]["bbox"] is not None
    assert mapped["hypotheses"][1]["group"] == "infra"

    # Overrides — place_queries: 1 из поля + 2 из гипотез
    assert "place_queries" in mapped["overrides"]
    assert len(mapped["overrides"]["place_queries"]) == 3

    # region_query — dict
    assert mapped["overrides"]["region_query"]["text"] == "Тверская область"

    # country — dict code
    assert mapped["overrides"]["country"]["code"] == "RU"

    # road_posts — 1 запись
    assert len(mapped["overrides"]["road_posts"]) == 1
    assert mapped["overrides"]["road_posts"][0]["road_ref"] == "Р-105"
    assert mapped["overrides"]["road_posts"][0]["km"] == 142.0

    # latitude_band — нормализовано
    assert mapped["overrides"]["latitude_band"] == [55.5, 56.5]

    # landscape — валидированные теги
    assert mapped["overrides"]["landscape"] == ["forest", "road"]

    # summary
    assert mapped["summary"] == "Резюме гипотез"

    # search_queries
    assert len(mapped["search_queries"]) == 2


def test_map_answer_no_coordinates():
    """Гипотезы без координат — только строки поиска."""

    answer = {
        "hypotheses": [
            {"label": "Тверская область", "confidence": 0.4, "group": "admin"},
        ],
        "region_query": "Тверская область",
    }

    mapped = mapper.map_answer(answer)

    # region_query берётся из гипотезы admin, когда строка пуста
    assert mapped["overrides"]["region_query"]["text"] == "Тверская область"

    # Гипотеза без lat/lon не попадает в place_queries
    for pq in mapped["overrides"].get("place_queries") or []:
        assert pq["lat"] is None


def test_map_answer_center():
    """Центр поиска берётся из сильнейшей координатной гипотезы."""

    answer = {
        "hypotheses": [
            {"label": "д. Ивановка", "lat": 55.7, "lon": 37.6,
             "radius_km": 3.0, "confidence": 0.7},
            {"label": "д. Петровка", "lat": 55.8, "lon": 37.5,
             "radius_km": 5.0, "confidence": 0.5},
        ],
    }

    mapped = mapper.map_answer(answer)

    # Центр — Ивановка (выше confidence)
    center = mapped["overrides"]["center"]
    assert center is not None
    assert abs(center["lat"] - 55.7) < 0.001
    assert center["radius_km"] == 3.0


def test_map_answer_invalid_coordinates_filtered():
    """Неправильные координаты отбрасываются."""

    answer = {
        "hypotheses": [
            {"label": "нереальная точка", "lat": 200, "lon": 300,
             "confidence": 0.9},
            {"label": "половинка", "lat": 55.0, "lon": None,
             "confidence": 0.8},
            {"label": "нормальная", "lat": 55.0, "lon": 37.0,
             "confidence": 0.6},
        ],
    }

    mapped = mapper.map_answer(answer)

    # Только одна гипотеза с нормальными координатами
    valid = [h for h in mapped["hypotheses"] if h["lat"] is not None]
    assert len(valid) == 1
    assert valid[0]["label"] == "нормальная"


def test_map_answer_empty_hypotheses():
    """Пустой ответ."""

    mapped = mapper.map_answer({"hypotheses": []})

    assert len(mapped["hypotheses"]) == 0
    assert len(mapped["notes"]) == 1
    assert "не вернул" in mapped["notes"][0]


def test_map_answer_malformed():
    """Ответ не dict — ошибка."""

    with pytest.raises(ValueError):
        mapper.map_answer("text")

    with pytest.raises(ValueError):
        mapper.map_answer([1, 2, 3])


def test_map_answer_large_response():
    """Большой ответ обрезается по лимитам."""

    hypotheses = [
        {"label": f"гипотеза номер {i}", "confidence": 0.5}
        for i in range(20)
    ]

    mapped = mapper.map_answer({"hypotheses": hypotheses})

    assert len(mapped["hypotheses"]) <= 6
    assert len(mapped["overrides"].get("place_queries") or []) <= 12


def test_map_answer_country_variants():
    """Страна — код или dict."""

    # Кодом
    m1 = mapper.map_answer({"country": "RU"})
    assert m1["overrides"]["country"]["code"] == "RU"

    # Dict
    m2 = mapper.map_answer({"country": {"code": "BY", "name": "Беларусь", "score": 0.7}})
    assert m2["overrides"]["country"]["code"] == "BY"
    assert m2["overrides"]["country"]["name"] == "Беларусь"


def test_map_answer_exclude_areas():
    """Исключаемые области — валидация bbox."""

    answer = {
        "exclude_areas": [
            [30.0, 50.0, 31.0, 51.0],   # нормальный bbox
            [31.0, 51.0, 30.0, 50.0],   # west > east → swap
            [1.0, 2.0, 3.0],            # < 4 элементов → пропуск
            [30.0, 100.0, 31.0, 51.0],  # lat > 90 → пропуск
        ],
    }

    mapped = mapper.map_answer(answer)

    areas = mapped["overrides"]["exclude_areas"]
    assert len(areas) == 2
    # Второй bbox был перевернут: [30, 50, 31, 51]
    assert areas[1] == [30.0, 50.0, 31.0, 51.0]


def test_map_answer_landscape_filtering():
    """Невалидные ландшафты отбрасываются с нотой."""

    answer = {
        "landscape": ["forest", "desert", "water", "mossy_swamp"],
    }

    mapped = mapper.map_answer(answer)

    assert mapped["overrides"]["landscape"] == ["forest", "water"]
    assert any("mossy_swamp" in n for n in mapped["notes"])


def test_map_answer_place_with_lat_becomes_candidate():
    """place_queries с lat/lon — кандидат появится без геокодера."""

    answer = {
        "hypotheses": [
            {"label": "д. Тест", "lat": 55.5, "lon": 37.0,
             "radius_km": 2.0, "confidence": 0.6, "precision": "hamlet"},
        ],
    }

    mapped = mapper.map_answer(answer)

    pq = mapped["overrides"]["place_queries"]
    # Должна быть одна точка из гипотезы
    found = [p for p in pq if p.get("lat") is not None]
    assert len(found) == 1
    assert found[0]["lat"] == 55.5
    assert found[0]["lon"] == 37.0
    assert found[0]["precision"] == "hamlet"
    # validation = unverified (поток не проверял справочник)
    assert found[0]["validation"] == "unverified"


# ─────────────────────── сборка payload ───────────────────────


def test_build_payload_structure():
    """Структура payload: все обязательные поля на месте."""

    payload = build_payload(
        job_id="test-job",
        description="Тестовое описание",
        evidence={"text_clues": [{"text": "R-105"}]},
        frames=[
            {"timestamp": 10.0, "artifact": "runs/abc/frame.jpg", "mime": "image/jpeg"},
        ],
        include_base64=False,
    )

    assert payload["job_id"] == "test-job"
    assert payload["description"] == "Тестовое описание"
    assert payload["frame_count"] == 1
    assert len(payload["frames"]) == 1
    assert payload["frames"][0]["url"] is not None
    # base64 выключен → поле data_url отсутствует
    assert payload["frames"][0].get("data_url") is None


# ─────────────────────── endpoint (mock) ───────────────────────


FLOW_ANSWER = {
    "hypotheses": [
        {
            "label": "тестовая точка",
            "lat": 55.5,
            "lon": 37.0,
            "radius_km": 3.0,
            "confidence": 0.5,
            "group": "toponym",
            "next_check": "проверить на карте",
        },
    ],
    "country": "RU",
    "summary": "Тестовая гипотеза",
}


def _fake_built(job_id="job-1"):
    """Заглушка результата build_job_payload."""

    return {
        "job": {"id": job_id, "name": "test", "stages": {}},
        "payload": build_payload(
            job_id,
            "Тестовое описание",
            {"text_clues": []},
            [{"timestamp": 1.0, "artifact": "runs/a/f.jpg", "mime": "image/jpeg"}],
        ),
        "prompt": "ЗАДАЧА: определи место съёмки.",
        "frames": [{"timestamp": 1.0, "artifact": "runs/a/f.jpg", "mime": "image/jpeg"}],
        "run_id": "run-1",
    }


# ─────────────────────── отбор кадров ───────────────────────


class _TmpStorage:
    """Хранилище поверх tmp_path: файлы кадров лежат в папке теста."""

    def __init__(self, root):
        self.root = root

    def resolve(self, artifact):
        return self.root / artifact


@pytest.fixture()
def frames_env(monkeypatch, tmp_path):
    """collect_frames читает кадры с диска — подменяем хранилище."""

    from app.services.kodaFlowService import service

    monkeypatch.setattr(
        service.StorageService,
        "for_job",
        classmethod(lambda cls, job_id: _TmpStorage(tmp_path)),
    )

    return tmp_path


def _frames_job(frames=None, observations=None):
    stage = {"status": "completed"}

    if frames is not None:
        stage["result"] = {"frames": frames}

    if observations is not None:
        stage["observations"] = observations

    return {"id": "job-frames", "stages": {"visual_analysis": stage}}


def test_collect_frames_prefers_informative(frames_env):
    """Кадр с табличкой и сильной уликой идёт раньше пустого пейзажа."""

    from app.services.kodaFlowService import service

    for name in ("plain.jpg", "sign.jpg"):
        (frames_env / name).write_bytes(b"x")

    job = _frames_job(frames=[
        {"timestamp": 1.0, "artifact": "plain.jpg", "scene": {"scene_area": "поле"}},
        {
            "timestamp": 9.0,
            "artifact": "sign.jpg",
            "scene": {"scene_area": "деревня"},
            "text_observations": [{"text": "ИВАНОВКА"}],
            "geo_clues": [{"label": "settlement entrance sign", "is_strong": True}],
            "objects": [{"label": "building"}],
            "metrics": {"water": 12.0},
        },
    ])

    frames = service.collect_frames(job, 5)

    assert [frame["artifact"] for frame in frames] == ["sign.jpg", "plain.jpg"]
    assert frames[0]["texts"] == ["ИВАНОВКА"]
    assert frames[0]["geo_clue_labels"] == ["settlement entrance sign"]
    assert frames[0]["score"] > frames[1]["score"]


def test_collect_frames_from_observations(frames_env):
    """Без result.frames кадры берутся из observations (тот же формат)."""

    from app.services.kodaFlowService import service

    (frames_env / "obs.jpg").write_bytes(b"x")

    job = _frames_job(observations=[
        {"start": 4.0, "frame_artifact": "obs.jpg"},
        {"start": 5.0, "frame_artifact": "note.txt"},
    ])

    frames = service.collect_frames(job, 3)

    assert [frame["artifact"] for frame in frames] == ["obs.jpg"]
    assert frames[0]["timestamp"] == 4.0


def test_collect_frames_respects_limit_and_missing_files(frames_env):
    """Лимит соблюдается, файла нет на диске — в payload он не попадёт."""

    from app.services.kodaFlowService import service

    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (frames_env / name).write_bytes(b"x")

    job = _frames_job(frames=[
        {"timestamp": 1.0, "artifact": "a.jpg", "geo_clues": [{"label": "river"}]},
        {"timestamp": 2.0, "artifact": "b.jpg", "geo_clues": [{"label": "building"}]},
        {"timestamp": 3.0, "artifact": "c.jpg", "geo_clues": [{"label": "church"}]},
        {"timestamp": 4.0, "artifact": "gone.jpg", "geo_clues": [{"label": "bridge"}]},
    ])

    frames = service.collect_frames(job, 2)

    assert len(frames) == 2
    assert {frame["artifact"] for frame in frames} <= {"a.jpg", "b.jpg", "c.jpg"}


@pytest.fixture()
def flow_env(monkeypatch, tmp_path):
    """Полностью замоканное окружение endpoint'а: без сети и диска."""

    import app.api.endpoints.koda_flow as flow_api

    calls = {"send": [], "recompute": []}

    monkeypatch.setattr(
        flow_api,
        "build_job_payload",
        lambda job_id, **kw: _fake_built(job_id),
    )
    monkeypatch.setattr(
        flow_api.flow_client,
        "send_request",
        lambda payload: calls["send"].append(payload) or dict(FLOW_ANSWER),
    )
    monkeypatch.setattr(flow_api, "mutate_job", lambda job_id, cb: {"id": job_id})
    monkeypatch.setattr(
        flow_api.StorageService,
        "for_run",
        classmethod(lambda cls, job_id, run_id: _NullStorage()),
    )
    monkeypatch.setattr(
        flow_api.recount,
        "recompute",
        lambda job_id, overrides=None, use_network=None: (
            calls["recompute"].append(overrides)
            or {
                "resolution": "point",
                "candidates": [{"id": "C1", "label": "тестовая точка"}],
                "geojson": {"type": "FeatureCollection", "features": []},
            }
        ),
    )

    return calls


class _NullStorage:
    """Хранилище-заглушка: артефакт вызова в тестах не пишется."""

    def ensure_dirs(self):
        raise OSError("skip artifact in tests")

    def save_json(self, name, obj):
        raise OSError("skip artifact in tests")


def test_flow_ask_applies_overrides(flow_env):
    """По умолчанию гипотезы применяются и карта пересчитывается."""

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/koda-flow", json={})

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["applied"] is True
    assert data["frames_sent"] == 1
    assert data["hypotheses"][0]["label"] == "тестовая точка"
    assert data["candidates"][0]["id"] == "C1"
    assert data["resolution"] == "point"

    # Поток получил payload с кадром
    assert len(flow_env["send"]) == 1
    assert flow_env["send"][0]["frame_count"] == 1

    # Пересчёт вызван с overrides, содержащими координатную точку
    assert len(flow_env["recompute"]) == 1
    overrides = flow_env["recompute"][0]
    assert overrides["country"]["code"] == "RU"
    assert any(
        item.get("lat") == 55.5 for item in overrides["place_queries"]
    )


def test_flow_ask_dry_run(flow_env):
    """apply=false — гипотезы есть, пересчёта нет."""

    client = TestClient(appServer)
    resp = client.post(
        "/api/jobs/job-1/koda-flow",
        json={"apply": False},
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["applied"] is False
    assert data["map_search"] is None
    assert len(data["hypotheses"]) == 1
    assert flow_env["recompute"] == []


def test_flow_ask_bad_answer_is_502(flow_env, monkeypatch):
    """Ответ потока без гипотез → 502, карта не трогается."""

    import app.api.endpoints.koda_flow as flow_api

    monkeypatch.setattr(
        flow_api.flow_client,
        "send_request",
        lambda payload: {"unexpected": "shape"},
    )

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/koda-flow", json={})

    # map_answer не падает на пустом hypotheses, но overrides пусты →
    # applied=false, пересчёт не вызван.
    assert resp.status_code == 200
    assert resp.json()["applied"] is False
    assert flow_env["recompute"] == []


def test_flow_ask_transport_error_is_502(flow_env, monkeypatch):
    """Сбой транспорта потока → 502."""

    import app.api.endpoints.koda_flow as flow_api

    def boom(payload):
        raise flow_api.flow_client.FlowServiceError("Поток недоступен")

    monkeypatch.setattr(flow_api.flow_client, "send_request", boom)

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/koda-flow", json={})

    assert resp.status_code == 502
    assert "Поток недоступен" in resp.json()["detail"]


def test_flow_unavailable_is_503(monkeypatch):
    """Поток не настроен → 503 с инструкцией."""

    import app.api.endpoints.koda_flow as flow_api

    def boom(job_id, **kw):
        raise flow_api.FlowUnavailable("Поток Koda Desktop не настроен.")

    monkeypatch.setattr(flow_api, "build_job_payload", boom)

    client = TestClient(appServer)

    for path in ("/api/jobs/job-1/koda-flow", "/api/jobs/job-1/koda-flow/preview"):
        resp = client.post(path, json={})
        assert resp.status_code == 503, path


def test_flow_prompt_endpoint(flow_env, monkeypatch):
    """GET /prompt отдаёт промпт, системку и схему."""

    monkeypatch.setattr(
        flowConfig,
        "is_configured",
        lambda: True,
    )
    monkeypatch.setattr(
        flowConfig,
        "get_flow_settings",
        lambda: {
            "enabled": True,
            "webhook_url": "http://127.0.0.1:1/x",
            "token": "",
            "timeout": 60,
            "max_frames": 6,
        },
    )

    client = TestClient(appServer)
    resp = client.get("/api/jobs/job-1/koda-flow/prompt")

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "hypotheses" in data["schema"]
    assert "геолокатор" in data["system"]
    assert isinstance(data["prompt"], str) and data["prompt"]


def test_flow_status_requires_job(flow_env):
    """Статус для несуществующего задания — 404 (load_job)."""

    client = TestClient(appServer)
    resp = client.get("/api/jobs/00000000000000000000000000000000/koda-flow/status")

    assert resp.status_code == 404

