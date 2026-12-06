"""Финальный поисковый промпт для агента-геолокатора.

Последний этап пайплайна. Собирает накопленный отчёт (улики речи и
OCR, ориентиры, дорогу, конспект, структуру, расшифровку, карту
гипотез), прикладывает кадры зданий и отправляет всё AI-провайдеру.
На выходе — готовый промпт для другого агента, конкретные объекты-
кандидаты с координатами и суженная зона поиска для карты.

Промпт переводит гипотезы в план поиска: приоритетные зоны,
объекты-кандидаты и последовательность проверок.
"""

import base64
import json
import math
import re
from io import BytesIO

from app.services.aiService import client
from app.services.aiService.client import _get_active_settings
from app.services.reportingService.reporting import render_evidence_json
from app.utils.errors import SkipStage
from app.utils.observations import observation


MAX_INPUT_CHARS = 24000

# Сколько кадров зданий прикладываем к запросу и какого размера.
MAX_FRAME_IMAGES = 3
MAX_FRAME_BYTES = 1_200_000
FRAME_MAX_SIDE = 1280

# Категории объектов, которые помогают опознать место по архитектуре.
ARCHITECTURE_CATEGORIES = {
    "architecture",
    "building",
    "ruin",
    "church",
    "temple",
    "house",
    "wall",
}

SYSTEM = """Ты — аналитик геолокации. По накопленному отчёту об анализе
видео и приложенным кадрам зданий (если они есть) составь план поиска
места съёмки и верни СТРОГО один JSON-объект без markdown и пояснений.

Структура JSON:
- "search_prompt": связный текст-задание (на русском) для другого
  агента-геолокатора, НЕ БОЛЕЕ 1200 словесных символов. Перечисли
  главные зацепки: регион и топонимы, надписи, речь, ориентиры,
  архитектуру, дорогу, ландшафт, время года. Отдели подтверждённые
  наблюдения от гипотез и укажи, что координаты не подтверждены.
  Добавь короткие шаги поиска.

- "candidates": массив из 3–8 КОНКРЕТНЫХ объектов-кандидатов, которые
  нужно проверить первыми. Это не абстрактные регионы, а названные
  места: усадьбы, храмы, деревни, перекрёстки, километровые точки.
  Каждый кандидат — объект:
  {"name": "Усадьба Знаменское-Раёк",
   "kind": "усадьба | храм | деревня | река | дорога | прочее",
   "region": "Тверская область",
   "lat": 56.85, "lon": 34.05,
   "coords_confidence": "exact" | "approx" | "none",
   "confidence": "low" | "medium" | "high",
   "reason": "почему подходит именно этот объект: архитектура, материал,
              планировка, ландшафт, речь, надписи",
   "next_check": "как проверить: OSM, панорамы, 2ГИС, реестр памятников,
                  форумы копателей"}
  Правила координат: указывай lat/lon, если знаешь место хотя бы
  приблизительно (coords_confidence "approx" допустима и полезна для
  карты). Не знаешь — lat/lon null и coords_confidence "none".
  Если приложены кадры зданий — опиши архитектуру (материал, стиль,
  состояние, эпоха) и подбери похожие известные объекты по памяти,
  включая заброшенные усадьбы и утраченные храмы региона.

- "narrowed_area": ОБЯЗАТЕЛЬНАЯ суженная зона поиска. Если есть
  координата топ-кандидата — центр на ней, radius_km 5–20. Если
  твёрдых зацепок нет — сузь по косвенным признакам (тип ландшафта,
  лес, ширина реки, полоса широт, язык, тип дорог, архитектура).

  Сужение обязательно: зона должна быть В РАЗЫ меньше исходной
  области. Если в отчёте есть блок "known_area" (область, которую
  уже вычислил анализ видео) — работай ВНУТРИ неё: бери кандидатов
  оттуда, центр ставь на топ-кандидате, а radius_km выбери так,
  чтобы площадь зоны была МИНИМУМ в 3 раза меньше площади
  known_area (для области ~25 км² это радиус ~1.6 км). Выходить за
  known_area можно только при явном противоречии, и тогда объясни
  его в "basis". Формат:
  {"lat": 56.5, "lon": 34.5, "radius_km": 60,
   "basis": "на чём основано сужение"}

- "hypotheses": массив 1–6 гипотез о месте съёмки в старом формате
  {"place", "region", "confidence", "reason", "next_check"} — для
  совместимости; самая сильная гипотеза первой.

- "search_queries": массив из 3–8 поисковых запросов (русский и
  английский). Обязательно добавь конкретные запросы вида
  «топ-5 заброшенных усадеб <регион>», «утраченные храмы <регион>»,
  если в видео есть соответствующие объекты.

Правила: не выдумывай факты; опирайся только на данные отчёта и
приложенные кадры; если твёрдых зацепок нет — ставь confidence "low"
и честно объясняй причину; самая сильная гипотеза — первой.

ГЛАВНОЕ ПРАВИЛО РЕГИОНА. Если в отчёте задан регион поиска
("region" в блоке "search_region" или "known_area" с названием
области) — ВСЕ кандидаты, гипотезы, narrowed_area и search_queries
обязаны относиться ТОЛЬКО к этому региону. Не предлагай объекты
в других областях, даже если они архитектурно похожи. Название
региона в отчёте — не пример, а жёсткое ограничение: оно пришло
из накопленных улик видео (карта, речь, топонимы). Если подходящих
объектов в этом регионе не знаешь — верни кандидатов с
coords_confidence "none" и честно укажи, что их нужно искать по
справочникам именно этого региона, но не подменяй регион другим.
"""

PROMPT = """Ниже отчёт об анализе видео. Составь по нему поисковый промпт,
кандидатов с координатами и суженную зону поиска. Верни JSON по схеме
из системного сообщения.

РЕГИОН ПОИСКА (из отчёта, обязателен к соблюдению):
{region}

Если приложены кадры зданий — используй их для опознания архитектуры
и подбора конкретных объектов-кандидатов ВНУТРИ этого региона.

ОТЧЁТ:
{report}
"""


def build_location_prompt(
    storage,
    stages: dict,
    progress,
) -> dict:
    """Собрать промпт по stages и сохранить его в результате этапа."""

    settings = _get_active_settings()

    if not settings["api_key"]:
        raise SkipStage(
            "AI-провайдер не настроен: добавьте AI_API_KEY "
            "в backend/.env, чтобы сформировать поисковый промпт."
        )

    progress(5, "Собираю отчёт для AI")

    job = _job_view(storage, stages)

    try:
        evidence = render_evidence_json(job)

    except Exception as error:
        evidence = _fallback_evidence(
            stages,
            str(error),
        )

    known = _known_area(stages)

    region = _region_text(stages, evidence, known)

    compact = _compact(evidence, known, region)

    frames = _collect_frame_images(
        storage,
        stages,
    )

    progress(
        20 if frames else 35,
        (
            f"Прикладываю кадры зданий: {len(frames)}"
            if frames
            else "Отправляю отчёт в AI"
        ),
    )

    prompt_text = PROMPT.format(
        region=region or "не определён — сузи по уликам отчёта",
        report=json.dumps(
            compact,
            ensure_ascii=False,
            indent=2,
        )
    )

    answer = _ask_ai(
        prompt_text,
        frames,
    )

    parsed = _parse_answer(str(answer.get("text") or ""))
    prompt = parsed["search_prompt"]

    if not prompt:
        raise RuntimeError(
            "AI вернул пустой поисковый промпт."
        )

    artifact = storage.save_text(
        "location_prompt.md",
        prompt,
    )

    progress(100, "Поисковый промпт готов")

    candidates = parsed["candidates"]
    narrowed = _clamp_to_known(
        parsed["narrowed_area"],
        known,
    )

    return {
        "prompt": prompt,
        "candidates": candidates,
        # Старое имя поля: UI и отчёты читают hypotheses.
        "hypotheses": candidates,
        "narrowed_area": narrowed,
        "known_area": known,
        "narrowing": _narrowing(known, narrowed),
        "search_queries": parsed["search_queries"],
        "provider": answer.get("provider"),
        "model": answer.get("model"),
        "sources": answer.get("sources") or [],
        "frames_attached": len(frames),
        "input": {
            "text_clues": len(compact.get("text_clues") or []),
            "transcript_segments": len(
                (compact.get("transcript") or {}).get("segments")
                or []
            ),
            "landmarks": len(
                (compact.get("landmarks") or {}).get("items")
                or []
            ),
            "road_episodes": len(
                (compact.get("road") or {}).get("episodes")
                or []
            ),
            "architecture_objects": len(
                compact.get("architecture") or []
            ),
        },
        "artifact": storage.relative(artifact),
        "observations": [
            observation(
                source="location_prompt",
                start=0.0,
                end=0.0,
                text=prompt,
                artifact=storage.relative(artifact),
                extractor="ai-service",
                data={
                    "kind": "location_search_prompt",
                    "provider": answer.get("provider"),
                    "model": answer.get("model"),
                    "sources": answer.get("sources") or [],
                    "is_coordinates": False,
                    "candidates": len(candidates),
                    "frames_attached": len(frames),
                },
            )
        ],
        "note": (
            "Промпт, гипотезы, кандидаты с координатами и суженная "
            "зона сформированы AI по накопленным уликам и кадрам "
            "зданий. Координаты кандидатов — версии для проверки, "
            "а не подтверждённые координаты съёмки."
        ),
    }


# Ответ содержит длинный JSON (промпт, 3–8 кандидатов, зона, запросы),
# а reasoning-модели ещё и тратят токены на размышления, поэтому лимит
# заметно выше обычного.
MAX_ANSWER_TOKENS = 16384


def _ask_ai(prompt: str, frames: list[tuple[bytes, str]]) -> dict:
    """Запрос к AI: с кадрами, а при отказе модели — без них."""

    if frames:
        try:
            return client.generate_with_images(
                prompt,
                frames,
                system=SYSTEM,
                json_mode=True,
                max_tokens=MAX_ANSWER_TOKENS,
            )

        except client.AiServiceError:
            # Модель без vision: этап не должен падать — работаем
            # по текстовому отчёту.
            pass

    return client.generate_text(
        prompt,
        system=SYSTEM,
        json_mode=True,
        max_tokens=MAX_ANSWER_TOKENS,
    )


def _collect_frame_images(
    storage,
    stages: dict,
) -> list[tuple[bytes, str]]:
    """Собрать кадры зданий из visual_analysis для vision-запроса."""

    visual = (
        (stages.get("visual_analysis") or {}).get("result") or {}
    )

    objects = visual.get("unique_objects") or []
    ordered = sorted(
        (
            item for item in objects
            if isinstance(item, dict)
            and _is_architecture(item)
            and item.get("best_frame")
        ),
        key=lambda item: _object_rank(item),
    )

    images: list[tuple[bytes, str]] = []
    seen: set[str] = set()

    for item in ordered:
        if len(images) >= MAX_FRAME_IMAGES:
            break

        artifact = str(item.get("best_frame") or "")

        if not artifact or artifact in seen:
            continue

        seen.add(artifact)

        data = _read_frame_bytes(storage, artifact)

        if data:
            images.append(data)

    return images


def _is_architecture(item: dict) -> bool:
    category = str(item.get("category") or "").lower()
    label = str(item.get("label") or "").lower()

    return category in ARCHITECTURE_CATEGORIES or label in {
        "building",
        "house",
        "wall",
        "church",
        "ruin",
    }


def _object_rank(item: dict) -> int:
    """Здания и храмы важнее прочих объектов."""

    label = str(item.get("label") or "").lower()

    if label in {"church", "temple", "ruin"}:
        return 0

    if label in {"building", "house", "wall"}:
        return 1

    return 2


def _read_frame_bytes(
    storage,
    artifact: str,
) -> tuple[bytes, str] | None:
    """Прочитать кадр и при необходимости ужать его."""

    try:
        path = storage.resolve(artifact)

    except (ValueError, OSError):
        return None

    if not path.is_file():
        return None

    try:
        raw = path.read_bytes()

    except OSError:
        return None

    if len(raw) <= MAX_FRAME_BYTES:
        return raw, _mime_for(path.suffix)

    try:
        from PIL import Image

        with Image.open(BytesIO(raw)) as image:
            image = image.convert("RGB")
            image.thumbnail(
                (FRAME_MAX_SIDE, FRAME_MAX_SIDE),
            )
            buffer = BytesIO()
            image.save(
                buffer,
                format="JPEG",
                quality=82,
            )
            return buffer.getvalue(), "image/jpeg"

    except Exception:
        return None


def _mime_for(suffix: str) -> str:
    value = (suffix or "").lower()

    if value in {".png"}:
        return "image/png"

    if value in {".webp"}:
        return "image/webp"

    return "image/jpeg"


_CONFIDENCE_WORDS = {"low", "medium", "high"}
_COORDS_CONFIDENCE = {"exact", "approx", "none"}


def _parse_answer(text: str) -> dict:
    """Разобрать ответ AI: промпт, кандидаты, зона и запросы.

    Ответ должен быть JSON. Если модель вернула обычный текст (не
    распарсился), считаем его поисковым промптом без кандидатов —
    этап не падает, а UI покажет то, что есть.
    """

    cleaned = str(text or "").strip()

    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]

    start = cleaned.find("{")
    end = cleaned.rfind("}")

    payload = None

    if start >= 0 and end > start:
        try:
            parsed = json.loads(cleaned[start:end + 1])

            if isinstance(parsed, dict):
                payload = parsed

        except json.JSONDecodeError:
            payload = None

    if payload is None:
        salvaged = _salvage_truncated(cleaned)

        if salvaged is not None:
            return salvaged

        return {
            "search_prompt": cleaned[:6000],
            "candidates": [],
            "hypotheses": [],
            "narrowed_area": None,
            "search_queries": [],
        }

    prompt = " ".join(
        str(
            payload.get("search_prompt")
            or payload.get("prompt")
            or ""
        ).split()
    )

    candidates = _normalize_candidates(
        payload.get("candidates")
        or payload.get("hypotheses")
    )

    return {
        "search_prompt": prompt[:6000],
        "candidates": candidates,
        "hypotheses": candidates,
        "narrowed_area": _normalize_area(
            payload.get("narrowed_area"),
        ),
        "search_queries": _clean_strings(
            payload.get("search_queries"),
            limit=8,
        ),
    }


def _salvage_truncated(text: str) -> dict | None:
    """Вытащить поля из JSON, который модель не дописала (лимит токенов).

    Обрезаем по последнему полному элементу: промпт берём как есть,
    из candidates берём только завершённые объекты, зону и запросы —
    если они успели поместиться. Если в тексте нет и начала схемы,
    считаем его обычным текстом (возвращаем None).
    """

    if '"search_prompt"' not in text or not text.lstrip().startswith("{"):
        return None

    prompt_match = re.search(
        r'"search_prompt"\s*:\s*"((?:[^"\\]|\\.)*)"?',
        text,
        re.S,
    )
    prompt = ""

    if prompt_match:
        try:
            prompt = json.loads(f'"{prompt_match.group(1)}"')
        except json.JSONDecodeError:
            prompt = prompt_match.group(1)

    prompt = " ".join(prompt.split())[:6000]

    candidates: list[dict] = []
    section = re.search(r'"(?:candidates|hypotheses)"\s*:\s*\[', text)

    if section:
        tail = text[section.end():]

        for chunk in re.findall(r"\{[^{}]*\}", tail):
            try:
                item = json.loads(chunk)
            except json.JSONDecodeError:
                continue

            candidates.append(item)

    candidates = _normalize_candidates(candidates)

    area = None
    area_match = re.search(r'"narrowed_area"\s*:\s*\{', text)

    if area_match:
        tail = text[area_match.start() + text[area_match.start():].find("{"):]
        end = tail.find("}")

        if end > 0:
            try:
                area = _normalize_area(json.loads(tail[:end + 1]))
            except json.JSONDecodeError:
                area = None

    queries: list[str] = []
    queries_match = re.search(r'"search_queries"\s*:\s*\[', text)

    if queries_match:
        tail = text[queries_match.end():]
        queries = [
            value
            for value in re.findall(r'"((?:[^"\\]|\\.)*)"', tail)
            if value.strip()
        ][:8]

    if not prompt and not candidates:
        return None

    return {
        "search_prompt": prompt or text[:6000],
        "candidates": candidates,
        "hypotheses": candidates,
        "narrowed_area": area,
        "search_queries": queries,
    }


def _normalize_candidates(value) -> list[dict]:
    """Оставить читаемых кандидатов с валидными координатами."""

    items = value if isinstance(value, list) else []
    result: list[dict] = []

    for raw in items[:8]:
        if not isinstance(raw, dict):
            continue

        name = " ".join(
            str(
                raw.get("name")
                or raw.get("place")
                or ""
            ).split()
        )

        if not name:
            continue

        confidence = str(raw.get("confidence") or "low").lower()

        if confidence not in _CONFIDENCE_WORDS:
            confidence = "low"

        lat = _number(raw.get("lat"), -90.0, 90.0)
        lon = _number(raw.get("lon"), -180.0, 180.0)

        coords_confidence = str(
            raw.get("coords_confidence") or ""
        ).lower()

        if coords_confidence not in _COORDS_CONFIDENCE:
            coords_confidence = (
                "approx" if lat is not None and lon is not None
                else "none"
            )

        if lat is None or lon is None:
            lat = None
            lon = None
            coords_confidence = "none"

        result.append({
            "name": name[:300],
            "kind": " ".join(
                str(raw.get("kind") or "").split()
            )[:80],
            "region": " ".join(
                str(raw.get("region") or "").split()
            )[:300],
            "lat": lat,
            "lon": lon,
            "coords_confidence": coords_confidence,
            "confidence": confidence,
            "reason": " ".join(
                str(raw.get("reason") or "").split()
            )[:600],
            "next_check": " ".join(
                str(raw.get("next_check") or "").split()
            )[:400],
        })

    return result


def _normalize_area(value) -> dict | None:
    """Суженная зона: центр + радиус, либо bbox."""

    if not isinstance(value, dict):
        return None

    lat = _number(value.get("lat"), -90.0, 90.0)
    lon = _number(value.get("lon"), -180.0, 180.0)
    radius = _number(value.get("radius_km"), 1.0, 500.0)

    if lat is not None and lon is not None:
        return {
            "lat": lat,
            "lon": lon,
            "radius_km": round(radius, 1) if radius else 60.0,
            "basis": " ".join(
                str(value.get("basis") or "").split()
            )[:500],
        }

    bbox = value.get("bbox")

    if isinstance(bbox, list) and len(bbox) == 4:
        numbers = [
            _number(item, -180.0, 180.0)
            for item in bbox
        ]

        if all(item is not None for item in numbers):
            return {
                "bbox": numbers,
                "basis": " ".join(
                    str(value.get("basis") or "").split()
                )[:500],
            }

    return None


# ── сужение относительно уже известной области ───────────


def _bbox_sides_km(bbox: list[float]) -> tuple[float, float]:
    """Стороны bbox в километрах: (запад-восток, север-юг)."""

    lon_span = max(bbox[2], bbox[0]) - min(bbox[2], bbox[0])
    lat_span = max(bbox[3], bbox[1]) - min(bbox[3], bbox[1])
    middle = (bbox[1] + bbox[3]) / 2.0

    return (
        abs(lon_span) * 111.32 * max(0.01, math.cos(math.radians(middle))),
        abs(lat_span) * 110.57,
    )


def _bbox_km2(bbox: list[float]) -> float:
    width, height = _bbox_sides_km(bbox)

    return width * height


def _known_area(stages: dict) -> dict | None:
    """Область поиска, которую уже вычислил анализ видео.

    AI обязан сужаться ВНУТРИ неё, иначе «суженная» зона окажется
    шире того, что уже известно. Берём готовую область карты, а если
    её нет — начальную рамку.
    """

    result = (
        (stages.get("map_localization") or {}).get("result") or {}
    )

    for key in ("area", "frame"):
        block = result.get(key) or {}
        bbox = block.get("bbox")

        if not isinstance(bbox, list) or len(bbox) != 4:
            continue

        numbers = [_number(item, -180.0, 180.0) for item in bbox]

        if any(item is None for item in numbers):
            continue

        width, height = _bbox_sides_km(numbers)
        area_km2 = _bbox_km2(numbers)

        if area_km2 <= 0:
            continue

        return {
            "source": f"map_localization.{key}",
            "label": str(block.get("label") or key)[:200],
            "bbox": numbers,
            "area_km2": round(area_km2, 1),
            "side_km": round(max(width, height), 1),
            "half_side_km": round(min(width, height) / 2.0, 1),
        }

    return None


def _region_text(
    stages: dict,
    evidence: dict,
    known: dict | None,
) -> str | None:
    """Человеческое название региона поиска.

    AI обязан строить кандидатов и гипотезы ТОЛЬКО внутри этого
    региона: он пришёл из накопленных улик видео (речь, топонимы,
    карта), а не из догадки модели. Порядок источников — от самого
    надёжного (вывод стадий) к самому общему (метка области).
    """

    result = (
        (stages.get("map_localization") or {}).get("result") or {}
    )

    # 1. Административный регион из полей ввода карты.
    values = (
        ((result.get("inputs") or {}).get("values") or {})
    )
    region_query = values.get("region_query") or {}
    text = " ".join(str(region_query.get("text") or "").split())

    if text:
        return text[:200]

    # 2. Название известной области (метка map_localization.area).
    if known and known.get("label"):
        label = " ".join(str(known["label"]).split())

        if label:
            return label[:200]

    # 3. Регион из профиля места.
    profile = (
        (stages.get("place_profile") or {}).get("result") or {}
    )
    text = " ".join(str(profile.get("region") or "").split())

    if text:
        return text[:200]

    # 4. Регион из отчёта (summary/profile).
    for block in (
        evidence.get("profile") or {},
        evidence,
    ):
        text = " ".join(str(block.get("region") or "").split())

        if text:
            return text[:200]

    return None


def _area_km2(area: dict) -> float:
    """Площадь зоны AI: круга или прямоугольника."""

    if area.get("radius_km"):
        return math.pi * float(area["radius_km"]) ** 2

    bbox = area.get("bbox")

    if isinstance(bbox, list) and len(bbox) == 4:
        return _bbox_km2(bbox)

    return 0.0


# Во сколько раз зона AI обязана быть меньше уже известной области.
MIN_NARROWING_FACTOR = 3.0


def _clamp_to_known(
    area: dict | None,
    known: dict | None,
) -> dict | None:
    """Зона AI должна быть в разы меньше уже известной области.

    Модель склонна рисовать круг «на весь регион» или вписывать его
    в известную область без запаса. Если её зона не меньше
    MIN_NARROWING_FACTOR раз, срезаем радиус до площади
    known/MIN_NARROWING_FACTOR, а центр, лежащий вне области, тянем
    к её центру. Ограничение честно помечается в basis — пользователь
    видит, что зона урезана, а не выбрана моделью.
    """

    if not area or not known:
        return area

    known_km2 = float(known.get("area_km2") or 0.0)
    budget_km2 = known_km2 / MIN_NARROWING_FACTOR

    if known_km2 <= 0 or _area_km2(area) <= budget_km2:
        return area

    limit_km = round(max(0.5, math.sqrt(budget_km2 / math.pi)), 2)
    bbox = known["bbox"]
    center_lat = (bbox[1] + bbox[3]) / 2.0
    center_lon = (bbox[0] + bbox[2]) / 2.0

    lat = area.get("lat")
    lon = area.get("lon")

    inside = (
        lat is not None
        and lon is not None
        and min(bbox[1], bbox[3]) <= lat <= max(bbox[1], bbox[3])
        and min(bbox[0], bbox[2]) <= lon <= max(bbox[0], bbox[2])
    )

    if not inside:
        lat = round(center_lat, 5)
        lon = round(center_lon, 5)

    note = (
        f"Зона срезана до {MIN_NARROWING_FACTOR}× меньше уже "
        f"известной области поиска "
        f"({known.get('label') or known['source']}, "
        f"{known.get('area_km2')} км²): AI предложил "
        f"{round(_area_km2(area), 1)} км². "
        f"Радиус уменьшен до {limit_km} км."
    )
    basis = area.get("basis") or ""

    return {
        "lat": lat,
        "lon": lon,
        "radius_km": limit_km,
        "basis": f"{basis} {note}".strip()[:700],
        "clamped": True,
    }


def _narrowing(
    known: dict | None,
    area: dict | None,
) -> dict | None:
    """Во сколько раз итоговая зона меньше известной области."""

    if not area:
        return None

    area_km2 = _area_km2(area)

    if area_km2 <= 0:
        return None

    known_km2 = float((known or {}).get("area_km2") or 0.0)

    return {
        "area_km2": round(area_km2, 1),
        "known_km2": round(known_km2, 1) if known_km2 else None,
        "known_source": (known or {}).get("source"),
        "factor": (
            round(known_km2 / area_km2, 1) if known_km2 else None
        ),
    }


def _number(value, low: float, high: float):
    """Привести значение к числу в допустимом диапазоне."""

    if value is None or value == "":
        return None

    try:
        number = float(value)

    except (TypeError, ValueError):
        return None

    if number != number:  # NaN
        return None

    if number < low or number > high:
        return None

    return round(number, 5)


def _clean_strings(value, limit: int) -> list[str]:
    items = value if isinstance(value, list) else []

    return [
        " ".join(str(item).split())[:300]
        for item in items[:limit]
        if str(item).strip()
    ]


def _job_view(storage, stages: dict) -> dict:
    """Минимальное представление задания для render_evidence_json."""

    name = None

    try:
        if storage.job_json.is_file():
            payload = json.loads(
                storage.job_json.read_text(encoding="utf-8")
            )
            name = payload.get("name")

    except (OSError, ValueError):
        name = None

    return {
        "id": storage.folder.name,
        "name": name,
        "stages": stages,
    }


def _fallback_evidence(stages: dict, error: str) -> dict:
    summary = (
        (stages.get("summary") or {}).get("result") or {}
    )
    place = (
        (stages.get("place_profile") or {}).get("result") or {}
    )
    landmarks = place or (
        (stages.get("landmarks") or {}).get("result") or {}
    )
    objects = (
        (stages.get("visual_analysis") or {}).get("result")
        or (stages.get("scene_objects") or {}).get("result")
        or {}
    )

    return {
        "summary": {
            "overview": summary.get("overview"),
            "topics": summary.get("topics") or [],
            "theses": summary.get("theses") or [],
        },
        "landmarks": {
            "items": landmarks.get("landmarks") or [],
            "geometry": landmarks.get("geometry") or {},
        },
        "unique_objects": objects.get("unique_objects") or [],
        "text_clues": [],
        "road": {},
        "transcript": {},
        "structure": {},
        "limitations": [
            "Полный отчёт собрать не удалось: "
            f"{error[:300]}",
        ],
    }


def _compact(evidence: dict, known_area: dict | None = None, region: str | None = None) -> dict:
    """Оставить самое полезное, чтобы не превысить лимит токенов."""

    geo = evidence.get("geo_scene") or {}
    map_queries = geo.get("map_queries") or {}
    transcript = evidence.get("transcript") or {}
    structure = evidence.get("structure") or {}
    road = evidence.get("road") or {}
    landmarks = evidence.get("landmarks") or {}
    objects = evidence.get("unique_objects") or []

    architecture = [
        {
            "label": item.get("label"),
            "label_ru": item.get("label_ru"),
            "category": item.get("category"),
            "best_timestamp": item.get("best_timestamp"),
            "count": item.get("count"),
        }
        for item in objects[:40]
        if isinstance(item, dict)
        and _is_architecture(item)
    ]

    compact = {
        "video": evidence.get("video"),
        "coordinates": evidence.get("coordinates"),
        # Регион поиска — жёсткое ограничение для AI.
        "search_region": region or "не определён — сузи по уликам отчёта",
        # Область, которую уже сузил анализ: AI обязан остаться внутри.
        "known_area": known_area,
        "summary": evidence.get("summary"),
        "architecture": architecture,
        "text_clues": _trim_clues(
            evidence.get("text_clues") or []
        ),
        "road": {
            "episodes": _trim_list(
                road.get("episodes") or [],
                8,
            ),
            "schematic": road.get("schematic") or {},
        },
        "landmarks": {
            "items": _trim_list(
                landmarks.get("items") or [],
                20,
            ),
            "geometry": landmarks.get("geometry") or {},
        },
        "faces": {
            "available": bool(
                (evidence.get("faces") or {}).get("available")
            ),
            "face_count": (
                evidence.get("faces") or {}
            ).get("face_count"),
        },
        "structure": {
            "sections": _trim_list(
                structure.get("sections") or [],
                12,
            ),
        },
        "transcript": {
            "language": transcript.get("language"),
            "speaker_method": transcript.get("speaker_method"),
            "turn_summary": transcript.get("turn_summary"),
            "segments": _trim_list(
                transcript.get("segments") or [],
                60,
            ),
        },
        "map_queries": map_queries,
        "limitations": evidence.get("limitations") or [],
    }

    if len(json.dumps(compact, ensure_ascii=False)) > MAX_INPUT_CHARS:
        compact["text_clues"] = compact["text_clues"][:20]
        compact["transcript"]["segments"] = (
            compact["transcript"]["segments"][:30]
        )
        compact["road"]["episodes"] = (
            compact["road"]["episodes"][:5]
        )
        compact["landmarks"]["items"] = (
            compact["landmarks"]["items"][:12]
        )

    return compact


def _trim_list(items: list, limit: int) -> list:
    return [
        item for item in items[:limit]
        if isinstance(item, (dict, list, str, int, float))
    ]


def _trim_clues(items: list) -> list:
    trimmed = []

    for item in items[:40]:
        if not isinstance(item, dict):
            continue

        copy = dict(item)

        if copy.get("excerpt"):
            copy["excerpt"] = str(copy["excerpt"])[:280]

        trimmed.append(copy)

    return trimmed
