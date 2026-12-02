"""
Интегрированный модуль для проекта ghostMap:
- сохраняет текущую модель проекта teamwork_twer;
- использует pomnirod.ru как первичный исторический источник;
- сопоставляет исторические населённые места с современными OSM-объектами;
- поддерживает геокодирование через Nominatim;
- формирует артефакты GeoJSON/CSV/JSON;
- добавляет пространственный анализ в стиле osm/PBF-пайплайна:
  поиск объектов рядом, фильтрацию, агрегаты и расширенные метаданные.

Важно:
- модуль не тянет GUI/Tkinter из исходного standalone-решения;
- модуль предназначен для встраивания в уже существующий backend проекта;
- API оставлен совместимым с существующим ghostMap.

Артефакты лежат в ``data/ghost_map/``.
Долгая генерация выполняется в фоновом потоке.
"""

from __future__ import annotations

import csv
import math
import os
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from app.config import DATA_DIR
from app.services.ghostMapService.common.http import (
    HttpError,
    request_json,
    request_text,
)
from app.services.ghostMapService.common.matching import best_match
from app.services.ghostMapService.common.status import (
    append_log,
    read_json as _read_json,
    write_json as _write_json,
)
from app.services.ghostMapService.common.textnorm import normalize_name
from app.services.ghostMapService.common.ttl_cache import TTLCache


# ─────────────────────── пути и артефакты ───────────────────────

ROOT = Path(
    os.getenv(
        "GHOST_MAP_DIR",
        str(DATA_DIR / "ghost_map"),
    )
)

PLACES_FILE = ROOT / "snm_1859_all.geojson"
GHOSTS_FILE = ROOT / "ghosts.geojson"
UNRESOLVED_FILE = ROOT / "unresolved.csv"
GEOCACHE_FILE = ROOT / "geocache.json"
META_FILE = ROOT / "meta.json"
MARKS_FILE = ROOT / "marks.json"
STATUS_FILE = ROOT / "status.json"
LOG_FILE = ROOT / "last_run.log"
OSM_CACHE_FILE = ROOT / "osm_places_tver.json"

NEARBY_FILE = ROOT / "nearby.geojson"
ANALYTICS_FILE = ROOT / "analytics.json"
MATCHES_FILE = ROOT / "matches.json"

CACHE_DIR = ROOT / "raw_html"

USER_AGENT = {
    "User-Agent": "ghost-map/2.0 (teamwork_twer integrated module)",
}

OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

VALID_SOURCES = ("pomnirod",)


# ─────────────────────── pomnirod.ru ───────────────────────

POMNIROD_TPL = (
    "https://pomnirod.ru/materialy-k-statyam/"
    "administrativno-territorialnoe-delenie-rossijskoj-imperii/"
    "gubernii-rossii/tverskaya-guberniya/naselennye-mesta-gubernii/"
    "{slug}/naselennye-mesta-{slug}/"
    "spisok-naselennyh-mest-{uzda}-uezda-za-1859-g.html"
)

UYEZDS = {
    "тверской": "tverskoj-uezd-tverskoj-gubernii",
    "бежецкий": "bezhetskij-uezd-tverskoj-gubernii",
    "весьегонский": "vesegonskij-uezd-tverskoj-gubernii",
    "вышневолоцкий": "vyshnevolockij-uezd-tverskoj-gubernii",
    "зубцовский": "zubcovskij-uezd-tverskoj-gubernii",
    "калязинский": "kalyazinskij-uezd-tverskoj-gubernii",
    "кашинский": "kashinskij-uezd-tverskoj-gubernii",
    "корчевский": "korchewskij-uezd-tverskoj-gubernii",
    "новоторжский": "novotorzhskij-uezd-tverskoj-gubernii",
    "осташковский": "ostashkovskij-uezd-tverskoj-gubernii",
    "ржевский": "rzhevskij-uezd-tverskoj-gubernii",
    "старицкий": "starickij-uezd-tverskoj-gubernii",
}

UYEZD_GEN = {
    "тверской": "tverskogo",
    "бежецкий": "bezhetskogo",
    "весьегонский": "vesegonskogo",
    "вышневолоцкий": "vyshnevolockogo",
    "зубцовский": "zubcovskogo",
    "калязинский": "kalyazinskogo",
    "кашинский": "kashinskogo",
    "корчевский": "korchewskogo",
    "новоторжский": "novotorzhskogo",
    "осташковский": "ostashkovskogo",
    "ржевский": "rzhevskogo",
    "старицкий": "starickogo",
}


def uyezd_url(name: str) -> str:
    try:
        return POMNIROD_TPL.format(
            slug=UYEZDS[name],
            uzda=UYEZD_GEN[name],
        )
    except KeyError:
        raise GhostMapError(f"Неизвестный уезд: {name}") from None


ROW_SEP = re.compile(r"\s*\|\s*")

ROW_RE = re.compile(
    r"(?P<num>\d{3,5})\s+"
    r"(?P<name>[А-ЯЁ][А-ЯЁа-яё\s\-]{1,60}?"
    r"(?:\s*\((?P<alias>[^)]+)\))?)\s+"
    r"(?P<kind>станция|сц|скот\.?\s*дв|пог|хут|высел|сл|с|д)\.\s*"
    r"(?P<ptype>"
    r"в\.\s*Пут\.\s*Сообщ\.|"
    r"(?:вл|каз|удил|влад|общ|соб|церк|зап|м)\.?"
    r"(?:\s*[иИ]\s*(?:вл|каз)\.?)?"
    r")\s+"
    r"при\.?\s*"
    r"(?P<position>[^0-9]+?)"
    r"(?P<nums>\d[\d\s.]{0,40}?)"
    r"(?=\s*\d{3,5}\s+[А-ЯЁ]|\s*$|\s+По\s)",
    re.IGNORECASE,
)

NUMBERED_RE = re.compile(r"^\s*\d+\.\s+(?P<body>.+)$")
NUMBERED_KIND_RE = re.compile(
    r"(?<![А-Яа-яЁё])"
    r"(?P<kind>станция|сц|скот\.?\s*дв|пог|хут|высел|сл|с|д)"
    r"(?P<dot>\.)?"
    r"(?=\s|$)",
    re.IGNORECASE,
)


class GhostMapError(RuntimeError):
    """Понятная ошибка генерации для API и лога."""


class GenerationBusy(GhostMapError):
    """Попытка запустить вторую генерацию одновременно."""


_LOCK = RLock()
_GEOCACHE_LOCK = RLock()
_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="ghost-map",
)

_GEOCACHE: dict[str, Any] | None = None
_GEOCACHE_DIRTY = 0
_GEOCACHE_FLUSH_LIMIT = 25

_ROADS_CACHE = TTLCache(ttl=600.0, limit=128)
_OVERPASS_CACHE = TTLCache(ttl=600.0, limit=64)


def ensure_dirs() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initial_status() -> dict:
    saved = _read_json(STATUS_FILE, {}) or {}

    if saved.get("running"):
        saved["running"] = False
        saved["state"] = "interrupted"
        saved["message"] = "Предыдущая генерация прервана перезапуском."
        saved["finished_at"] = saved.get("finished_at") or _now()

    return {
        "running": False,
        "state": "idle",
        "progress": 0,
        "message": "Генерация ещё не запускалась.",
        "started_at": None,
        "finished_at": None,
        "error": None,
        "stage": None,
        **saved,
    }


_STATUS = _initial_status()


def _set_status(**patch: Any) -> None:
    with _LOCK:
        _STATUS.update(patch)
        try:
            _write_json(STATUS_FILE, _STATUS)
        except OSError:
            pass


def status() -> dict:
    with _LOCK:
        payload = dict(_STATUS)

    payload["meta"] = _read_json(META_FILE, None)
    payload["uyezds"] = list(UYEZDS)
    return payload


def _log(message: str) -> None:
    append_log(LOG_FILE, message)


def _clean_text(text: str) -> str:
    text = text.replace("&nbsp;", " ")
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


def _point_segment_distance_m(
    lat: float,
    lon: float,
    a_lat: float,
    a_lon: float,
    b_lat: float,
    b_lon: float,
) -> float:
    mean_lat = math.radians((lat + a_lat + b_lat) / 3.0)
    kx = 111320.0 * math.cos(mean_lat)
    ky = 110540.0
    px, py = lon * kx, lat * ky
    ax, ay = a_lon * kx, a_lat * ky
    bx, by = b_lon * kx, b_lat * ky
    abx = bx - ax
    aby = by - ay
    apx = px - ax
    apy = py - ay
    ab2 = abx * abx + aby * aby
    if ab2 == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, (apx * abx + apy * aby) / ab2))
    cx = ax + t * abx
    cy = ay + t * aby
    return math.hypot(px - cx, py - cy)


def _distance_to_linestring_m(lat: float, lon: float, coordinates: list[list[float]]) -> float | None:
    if len(coordinates) < 2:
        return None
    best: float | None = None
    for i in range(len(coordinates) - 1):
        a = coordinates[i]
        b = coordinates[i + 1]
        if len(a) < 2 or len(b) < 2:
            continue
        dist = _point_segment_distance_m(lat, lon, a[1], a[0], b[1], b[0])
        if best is None or dist < best:
            best = dist
    return best


def _empty_collection() -> dict:
    return {"type": "FeatureCollection", "features": []}


def fetch_html(url: str, cache_name: str) -> str:
    ensure_dirs()
    cache = CACHE_DIR / cache_name
    if cache.is_file():
        return cache.read_text(encoding="utf-8")
    try:
        text = request_text(url, timeout=30, attempts=2)
    except HttpError as error:
        raise GhostMapError(f"pomnirod недоступен: {error}; URL: {url}") from error
    if len(text) <= 3000:
        raise GhostMapError(
            f"pomnirod вернул слишком короткий ответ ({len(text)} символов) для {url}"
        )
    cache.write_text(text, encoding="utf-8")
    time.sleep(1.5)
    return text


def _overpass(query: str, timeout: int) -> dict:
    cached = _OVERPASS_CACHE.get((query, timeout))
    if cached is not None:
        return cached
    try:
        result = request_json(
            OVERPASS_URLS,
            method="POST",
            data={"data": query},
            timeout=timeout,
            attempts=2,
        )
        _OVERPASS_CACHE.set((query, timeout), result)
        return result
    except HttpError as error:
        _log(f"overpass: {error}")
        raise GhostMapError(
            "Overpass недоступен: "
            f"{error}. Проверьте сеть или положите кэш osm_places_tver.json."
        ) from error


def _parse_pipe_rows(text: str) -> list[dict]:
    rows: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if line.count("|") < 3:
            continue
        parts = ROW_SEP.split(line)
        if len(parts) < 5:
            continue
        number_raw = parts[0].strip()
        if number_raw.isdigit() or (number_raw and number_raw[0].isdigit()):
            name = parts[1].strip()
            kind = parts[2].strip()
            position = parts[3].strip()
            rest = parts[4:]
        else:
            name = parts[0].strip()
            kind = parts[1].strip()
            position = parts[2].strip()
            rest = parts[3:]
        if not name or len(name) < 2:
            continue
        numbers: list[float] = []
        for token in rest:
            for match in re.findall(r"\d+(?:\.\d+)?", token):
                try:
                    numbers.append(float(match))
                except ValueError:
                    pass
        rows.append(
            {
                "name": name,
                "alias": None,
                "kind": kind,
                "position": position,
                "numbers": numbers,
            }
        )
    return rows


def _parse_flow_rows(text: str) -> list[dict]:
    rows: list[dict] = []
    for match in ROW_RE.finditer(text):
        numbers = [
            float(value)
            for value in re.findall(r"\d+(?:\.\d+)?", match.group("nums"))
        ]
        rows.append(
            {
                "name": match.group("name").strip(),
                "alias": match.group("alias"),
                "kind": match.group("kind").strip(),
                "position": match.group("position").strip(),
                "numbers": numbers,
            }
        )
    return rows


def _parse_numbered_rows(text: str) -> list[dict]:
    rows: list[dict] = []
    for line in text.splitlines():
        match = NUMBERED_RE.match(line.strip())
        if not match:
            continue
        body = match.group("body").strip()
        kind_match = NUMBERED_KIND_RE.search(body)
        if not kind_match:
            continue
        name = body[:kind_match.start()].strip(" ,;")
        if len(name) < 2:
            continue
        rest = body[kind_match.end():].strip(" ,;")
        position = rest
        if position.casefold().startswith("при"):
            position = position[3:].strip()
        else:
            lowered = position.casefold()
            marker = lowered.find(" при ")
            if marker >= 0:
                position = position[marker + 5:]
        numbers = [float(value) for value in re.findall(r"\d+(?:\.\d+)?", position)]
        position_text = re.split(r"\d", position, maxsplit=1)[0].strip(" .,;")
        rows.append(
            {
                "name": name,
                "alias": None,
                "kind": f"{kind_match.group('kind')}.",
                "position": position_text,
                "numbers": numbers,
            }
        )
    return rows


def parse_snm(html: str) -> list[dict]:
    raw_text = re.sub(r"<[^>]+>", " ", html)
    numbered_rows = _parse_numbered_rows(raw_text)

    text = _clean_text(raw_text)
    rows = _parse_pipe_rows(text)

    if len(rows) < 5:
        rows.extend(_parse_flow_rows(text))

    if not rows:
        rows = numbered_rows

    return rows


def to_geojson(items: list[dict]) -> dict:
    features = []
    for item in items:
        if item.get("lat") is None or item.get("lon") is None:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [item["lon"], item["lat"]],
                },
                "properties": {
                    key: value for key, value in item.items() if key not in ("lat", "lon")
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


def fetch_modern_places() -> list[dict]:
    ensure_dirs()
    if OSM_CACHE_FILE.is_file():
        cached = _read_json(OSM_CACHE_FILE, {}) or {}
        elements = cached.get("elements")
        if elements:
            return elements
    query = """
    [out:json][timeout:300];
    area["ISO3166-2"="RU-TVE"]->.a;
    nwr(area.a)[place~"^(village|hamlet|town|isolated_dwelling|suburb)$"];
    out center tags;
    """
    data = _overpass(query, timeout=300)
    _write_json(OSM_CACHE_FILE, data)
    return data.get("elements") or []


def _geocache() -> dict:
    global _GEOCACHE
    if _GEOCACHE is None:
        _GEOCACHE = _read_json(GEOCACHE_FILE, {}) or {}
    return _GEOCACHE


def _geocache_flush() -> None:
    global _GEOCACHE_DIRTY
    with _GEOCACHE_LOCK:
        if _GEOCACHE is not None and _GEOCACHE_DIRTY:
            _write_json(GEOCACHE_FILE, _GEOCACHE)
            _GEOCACHE_DIRTY = 0


def geocode(name: str) -> list[dict]:
    global _GEOCACHE_DIRTY
    cache = _geocache()
    key = normalize_name(name)
    if key in cache:
        return cache[key]
    params = {
        "q": f"{name}, Тверская область, Россия",
        "format": "jsonv2",
        "limit": 3,
        "countrycodes": "ru",
        "viewbox": "31.0,58.9,38.6,56.2",
        "bounded": 1,
    }
    try:
        payload = request_json(
            "https://nominatim.openstreetmap.org/search",
            params=params,
            timeout=20,
            attempts=2,
        )
        result = [
            {
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "display": item.get("display_name", ""),
            }
            for item in payload
        ]
    except (HttpError, KeyError, TypeError, ValueError) as error:
        _log(f"nominatim {name}: {error}")
        result = []
    with _GEOCACHE_LOCK:
        cache[key] = result
        _GEOCACHE_DIRTY += 1
        if _GEOCACHE_DIRTY >= _GEOCACHE_FLUSH_LIMIT:
            _write_json(GEOCACHE_FILE, cache)
            _GEOCACHE_DIRTY = 0
    time.sleep(1.1)
    return result


def _load_pomnirod(names: list[str], skip_fetch: bool) -> list[dict]:
    rows: list[dict] = []
    failures: list[str] = []
    for index, name in enumerate(names):
        _set_status(
            progress=2 + 18 * index / max(len(names), 1),
            stage="fetch_pomnirod",
            message=f"СНМ (pomnirod): {name}",
        )
        if skip_fetch:
            cache = CACHE_DIR / f"{name}.html"
            if not cache.is_file():
                failures.append(f"{name}: нет кэша raw_html/{name}.html")
                _log(failures[-1])
                continue
            try:
                html = cache.read_text(encoding="utf-8")
            except OSError as error:
                failures.append(f"{name}: кэш недоступен ({error})")
                _log(failures[-1])
                continue
        else:
            url = uyezd_url(name)
            try:
                html = fetch_html(url, f"{name}.html")
            except GhostMapError as error:
                failures.append(str(error))
                _log(failures[-1])
                continue
        parsed = parse_snm(html)
        for row in parsed:
            row["uyezd"] = name
            row["source"] = "pomnirod"
            row["source_year"] = 1859
        rows.extend(parsed)
        _log(f"{name}: распарсено {len(parsed)} НП; всего накоплено {len(rows)}")
    if not rows:
        raise GhostMapError(
            "pomnirod недоступен или не дал строк. "
            + ("Ошибки: " + "; ".join(failures) if failures else "Проверьте доступ к pomnirod.ru.")
        )
    return rows


def _build_modern_index(modern: list[dict]) -> dict[str, list[dict]]:
    by_name: dict[str, list[dict]] = {}
    for item in modern:
        norm = normalize_name(item["name"])
        by_name.setdefault(norm, []).append(item)
    return by_name


def _extract_modern_places(elements: list[dict]) -> list[dict]:
    modern: list[dict] = []
    for element in elements:
        tags = element.get("tags", {})
        name = tags.get("name")
        if not name:
            continue
        lat = element.get("lat") or element.get("center", {}).get("lat")
        lon = element.get("lon") or element.get("center", {}).get("lon")
        if lat is None or lon is None:
            continue
        modern.append(
            {
                "name": name,
                "lat": float(lat),
                "lon": float(lon),
                "place": tags.get("place", ""),
                "osm_type": element.get("type"),
                "osm_id": element.get("id"),
                "tags": tags,
            }
        )
    return modern


def _match_historical_to_modern(
    all_rows: list[dict],
    modern: list[dict],
    use_nominatim: bool,
) -> tuple[list[dict], list[dict], list[dict], list[dict], int]:
    by_name = _build_modern_index(modern)
    matched: list[dict] = []
    ghosts: list[dict] = []
    unresolved: list[dict] = []
    match_details: list[dict] = []
    total = len(all_rows)
    geocoded = 0
    try:
        for index, row in enumerate(all_rows):
            normalized = normalize_name(row["name"])
            candidates = by_name.get(normalized, [])
            hit = candidates[0] if candidates else None
            match_mode = None
            confidence = 1.0 if hit else 0.0
            if len(candidates) > 1:
                row["ambiguous"] = True
            if hit is None:
                best = best_match(normalized, by_name)
                if best:
                    hit = by_name[best][0]
                    row["fuzzy"] = True
                    match_mode = "osm_fuzzy"
                    confidence = 0.75
            else:
                match_mode = "osm_exact"
            if hit is not None:
                row.update(
                    lat=hit["lat"],
                    lon=hit["lon"],
                    match=match_mode or "osm_exact",
                    modern_name=hit["name"],
                    modern_place=hit.get("place"),
                    osm_id=hit.get("osm_id"),
                )
                matched.append(row)
                match_details.append(
                    {
                        "historical_name": row["name"],
                        "normalized_name": normalized,
                        "uyezd": row.get("uyezd"),
                        "match": row["match"],
                        "confidence": confidence,
                        "modern_name": hit["name"],
                        "modern_place": hit.get("place"),
                        "lat": hit["lat"],
                        "lon": hit["lon"],
                    }
                )
                continue
            ghost = dict(row)
            if use_nominatim:
                result = geocode(row["name"])
                geocoded += 1
                if result:
                    ghost.update(
                        lat=result[0]["lat"],
                        lon=result[0]["lon"],
                        match="nominatim",
                        modern_name=result[0]["display"],
                        approximate=True,
                    )
                    confidence = 0.45
                    match_details.append(
                        {
                            "historical_name": row["name"],
                            "normalized_name": normalized,
                            "uyezd": row.get("uyezd"),
                            "match": "nominatim",
                            "confidence": confidence,
                            "modern_name": result[0]["display"],
                            "modern_place": None,
                            "lat": result[0]["lat"],
                            "lon": result[0]["lon"],
                        }
                    )
            ghosts.append(ghost)
            if ghost.get("lat") is None:
                unresolved.append(ghost)
            if index % 10 == 0:
                _set_status(
                    progress=40 + 30 * index / max(total, 1),
                    stage="match",
                    message=f"Сопоставление: {index + 1}/{total}; Nominatim={geocoded}",
                )
    finally:
        _geocache_flush()
    return matched, ghosts, unresolved, match_details, geocoded


def _fetch_nearby_features(lat: float, lon: float, radius_m: int) -> list[dict]:
    radius_m = max(50, min(int(radius_m), 20000))
    query = f"""
[out:json][timeout:60];
(
  node(around:{radius_m},{lat},{lon})[amenity];
  node(around:{radius_m},{lat},{lon})[historic];
  node(around:{radius_m},{lat},{lon})[tourism];
  node(around:{radius_m},{lat},{lon})[railway];
  node(around:{radius_m},{lat},{lon})[bridge];
  way(around:{radius_m},{lat},{lon})[waterway];
  way(around:{radius_m},{lat},{lon})[highway];
  way(around:{radius_m},{lat},{lon})[natural];
  way(around:{radius_m},{lat},{lon})[landuse];
  relation(around:{radius_m},{lat},{lon})[natural];
);
out center tags geom;
"""
    payload = _overpass(query, timeout=60)
    features: list[dict] = []
    for el in payload.get("elements") or []:
        tags = el.get("tags") or {}
        geometry_type = None
        geometry = None
        if el.get("type") == "node":
            if el.get("lat") is None or el.get("lon") is None:
                continue
            geometry_type = "Point"
            geometry = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
        elif el.get("center"):
            geometry_type = "Point"
            geometry = {
                "type": "Point",
                "coordinates": [el["center"]["lon"], el["center"]["lat"]],
            }
        elif el.get("geometry"):
            coords = [
                [pt["lon"], pt["lat"]]
                for pt in el["geometry"]
                if pt.get("lon") is not None and pt.get("lat") is not None
            ]
            if len(coords) >= 2:
                geometry_type = "LineString"
                geometry = {"type": "LineString", "coordinates": coords}
        if geometry_type is None or geometry is None:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "osm_type": el.get("type"),
                    "osm_id": el.get("id"),
                    "name": tags.get("name"),
                    "amenity": tags.get("amenity"),
                    "historic": tags.get("historic"),
                    "tourism": tags.get("tourism"),
                    "railway": tags.get("railway"),
                    "bridge": tags.get("bridge"),
                    "highway": tags.get("highway"),
                    "waterway": tags.get("waterway"),
                    "natural": tags.get("natural"),
                    "landuse": tags.get("landuse"),
                    "tags": tags,
                },
            }
        )
    return features


def _classify_feature(feature: dict) -> str:
    props = feature.get("properties") or {}
    if props.get("historic"):
        return "historic"
    if props.get("amenity") == "place_of_worship":
        return "landmark"
    if props.get("tourism"):
        return "landmark"
    if props.get("bridge"):
        return "bridge"
    if props.get("railway"):
        return "railway"
    if props.get("waterway"):
        return "water"
    if props.get("highway"):
        return "road"
    if props.get("natural") or props.get("landuse"):
        return "areal"
    return "other"


def _distance_to_feature_m(lat: float, lon: float, feature: dict) -> float | None:
    geometry = feature.get("geometry") or {}
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if gtype == "Point" and isinstance(coords, list) and len(coords) >= 2:
        return _haversine_m(lat, lon, coords[1], coords[0])
    if gtype == "LineString" and isinstance(coords, list):
        return _distance_to_linestring_m(lat, lon, coords)
    return None


def analyze_nearby(points: list[dict], radius_m: int = 3000, limit_points: int = 200) -> dict:
    selected = [
        point for point in points
        if point.get("lat") is not None and point.get("lon") is not None
    ][:limit_points]
    nearby_features: list[dict] = []
    summaries: list[dict] = []
    for index, point in enumerate(selected):
        lat = float(point["lat"])
        lon = float(point["lon"])
        _set_status(
            progress=72 + 18 * index / max(len(selected), 1),
            stage="nearby",
            message=(
                f"Пространственный анализ: {index + 1}/{len(selected)} "
                f"({point.get('name', 'без названия')})"
            ),
        )
        try:
            items = _fetch_nearby_features(lat, lon, radius_m=radius_m)
        except GhostMapError as error:
            _log(f"nearby {point.get('name')}: {error}")
            items = []
        counts = {
            "road": 0,
            "water": 0,
            "bridge": 0,
            "railway": 0,
            "landmark": 0,
            "historic": 0,
            "areal": 0,
            "other": 0,
        }
        nearest_by_type: dict[str, float] = {}
        for feature in items:
            kind = _classify_feature(feature)
            counts[kind] = counts.get(kind, 0) + 1
            distance = _distance_to_feature_m(lat, lon, feature)
            feature["properties"]["related_place"] = point.get("name")
            feature["properties"]["related_uyezd"] = point.get("uyezd")
            feature["properties"]["feature_kind"] = kind
            feature["properties"]["distance_m"] = round(distance, 1) if distance is not None else None
            nearby_features.append(feature)
            if distance is not None:
                best = nearest_by_type.get(kind)
                if best is None or distance < best:
                    nearest_by_type[kind] = distance
        summaries.append(
            {
                "name": point.get("name"),
                "uyezd": point.get("uyezd"),
                "lat": lat,
                "lon": lon,
                "radius_m": radius_m,
                "counts": counts,
                "nearest_m": {key: round(value, 1) for key, value in nearest_by_type.items()},
            }
        )
    return {
        "type": "FeatureCollection",
        "features": nearby_features,
        "summary": summaries,
        "meta": {
            "points_analyzed": len(selected),
            "radius_m": radius_m,
        },
    }


def _aggregate_analytics(
    parsed_count: int,
    matched: list[dict],
    ghosts: list[dict],
    unresolved: list[dict],
    nearby_data: dict | None,
) -> dict:
    by_uyezd: dict[str, dict[str, int]] = {}
    def bump(uyezd: str, key: str) -> None:
        entry = by_uyezd.setdefault(
            uyezd,
            {"parsed": 0, "matched": 0, "ghosts": 0, "unresolved": 0},
        )
        entry[key] += 1
    all_items = []
    all_items.extend((item, "matched") for item in matched)
    all_items.extend((item, "ghosts") for item in ghosts)
    all_items.extend((item, "unresolved") for item in unresolved)
    seen_parsed: set[tuple[str, str]] = set()
    for item, bucket in all_items:
        uyezd = item.get("uyezd") or ""
        name = item.get("name") or ""
        key = (uyezd, name)
        if key not in seen_parsed:
            bump(uyezd, "parsed")
            seen_parsed.add(key)
        bump(uyezd, bucket)
    nearby_rollup = {"points_analyzed": 0, "feature_count": 0, "top_types": {}}
    if nearby_data:
        nearby_rollup["points_analyzed"] = nearby_data.get("meta", {}).get("points_analyzed", 0)
        nearby_rollup["feature_count"] = len(nearby_data.get("features") or [])
        top_types: dict[str, int] = {}
        for feature in nearby_data.get("features") or []:
            kind = feature.get("properties", {}).get("feature_kind") or "other"
            top_types[kind] = top_types.get(kind, 0) + 1
        nearby_rollup["top_types"] = dict(sorted(top_types.items(), key=lambda x: (-x[1], x[0])))
    return {
        "generated_at": _now(),
        "parsed_count": parsed_count,
        "matched_count": len(matched),
        "ghosts_count": len(ghosts),
        "unresolved_count": len(unresolved),
        "match_rate": round(len(matched) / parsed_count, 4) if parsed_count else 0.0,
        "by_uyezd": by_uyezd,
        "nearby": nearby_rollup,
    }


def _validate_options(options: dict) -> tuple[str, list[str], bool, bool, bool, int]:
    source = str(options.get("source") or "pomnirod").lower()
    if source not in VALID_SOURCES:
        raise GhostMapError(
            f"Неизвестный источник: {source}. Допустимо: {', '.join(VALID_SOURCES)}."
        )
    requested = str(options.get("uyezd") or "").strip().lower()
    if requested:
        names = [name for name in UYEZDS if requested in name]
        if not names:
            raise GhostMapError(
                f"Неизвестный уезд: {options.get('uyezd')}. Доступны: {', '.join(UYEZDS)}."
            )
    else:
        names = list(UYEZDS)
    use_nominatim = bool(options.get("use_nominatim"))
    skip_fetch = bool(options.get("skip_fetch"))
    analyze_spatial = bool(options.get("analyze_spatial", True))
    try:
        nearby_radius = int(options.get("nearby_radius_m", 3000))
    except (TypeError, ValueError):
        raise GhostMapError("nearby_radius_m должен быть целым числом.") from None
    if nearby_radius < 50 or nearby_radius > 20000:
        raise GhostMapError("nearby_radius_m должен быть в диапазоне 50..20000.")
    return source, names, use_nominatim, skip_fetch, analyze_spatial, nearby_radius


def run_generation(options: dict | None = None) -> dict:
    options = dict(options or {})
    source, names, use_nominatim, skip_fetch, analyze_spatial, nearby_radius = _validate_options(options)
    ensure_dirs()
    _log(
        "СТАРТ генерации: "
        f"источник={source}, nominatum={use_nominatim}, spatial={analyze_spatial}, nearby_radius_m={nearby_radius}"
    )
    _set_status(
        progress=1,
        state="running",
        stage="fetch_pomnirod",
        message=f"Загрузка источника: {source}",
    )
    all_rows = _load_pomnirod(names, skip_fetch)
    _set_status(progress=24, stage="fetch_osm", message=f"Загружено НП: {len(all_rows)}. Загрузка OSM…")
    modern_elements = fetch_modern_places()
    modern = _extract_modern_places(modern_elements)
    _set_status(progress=38, stage="match", message=f"Современных НП OSM: {len(modern)}. Сопоставление…")
    matched, ghosts, unresolved, match_details, geocoded = _match_historical_to_modern(
        all_rows=all_rows,
        modern=modern,
        use_nominatim=use_nominatim,
    )
    if analyze_spatial:
        nearby_data = analyze_nearby(
            points=matched if matched else ghosts,
            radius_m=nearby_radius,
            limit_points=200,
        )
    else:
        nearby_data = {
            "type": "FeatureCollection",
            "features": [],
            "summary": [],
            "meta": {
                "points_analyzed": 0,
                "radius_m": nearby_radius,
                "disabled": True,
            },
        }
    _set_status(progress=92, stage="save", message="Сохранение артефактов…")
    places_geojson = to_geojson(matched)
    ghosts_geojson = to_geojson(ghosts)
    _write_json(PLACES_FILE, places_geojson)
    _write_json(GHOSTS_FILE, ghosts_geojson)
    _write_json(NEARBY_FILE, nearby_data)
    _write_json(MATCHES_FILE, match_details)
    with UNRESOLVED_FILE.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["уезд", "название", "альтернативное", "тип", "при", "жителей"])
        for row in unresolved:
            population = row["numbers"][-2:] if len(row["numbers"]) >= 2 else []
            writer.writerow(
                [
                    row.get("uyezd", ""),
                    row.get("name", ""),
                    row.get("alias") or "",
                    row.get("kind", ""),
                    row.get("position", ""),
                    " + ".join(map(str, population)),
                ]
            )
    analytics = _aggregate_analytics(
        parsed_count=len(all_rows),
        matched=matched,
        ghosts=ghosts,
        unresolved=unresolved,
        nearby_data=nearby_data,
    )
    _write_json(ANALYTICS_FILE, analytics)
    meta = {
        "generated_at": _now(),
        "source": source,
        "uyezds": names,
        "options": {
            "uyezd": options.get("uyezd"),
            "use_nominatim": use_nominatim,
            "skip_fetch": skip_fetch,
            "source": source,
            "analyze_spatial": analyze_spatial,
            "nearby_radius_m": nearby_radius,
        },
        "counts": {
            "parsed": len(all_rows),
            "matched": len(matched),
            "ghosts": len(ghosts),
            "unresolved": len(unresolved),
            "matched_osm": sum(1 for item in matched if str(item.get("match", "")).startswith("osm")),
            "matched_nominatim": sum(1 for item in ghosts if item.get("match") == "nominatim"),
            "geocoded_requests": geocoded,
            "modern_osm_places": len(modern),
            "nearby_features": len(nearby_data.get("features") or []),
        },
        "files": {
            "places": PLACES_FILE.name,
            "ghosts": GHOSTS_FILE.name,
            "unresolved": UNRESOLVED_FILE.name,
            "geocache": GEOCACHE_FILE.name,
            "nearby": NEARBY_FILE.name,
            "analytics": ANALYTICS_FILE.name,
            "matches": MATCHES_FILE.name,
        },
        "pipeline": [
            "fetch_pomnirod",
            "parse_snm",
            "fetch_osm",
            "match",
            "nearby" if analyze_spatial else "nearby_skipped",
            "save",
        ],
    }
    _write_json(META_FILE, meta)
    _set_status(
        running=False,
        state="completed",
        progress=100,
        stage="done",
        message=(
            "Готово: "
            f"совпало {len(matched)}, привидений {len(ghosts)}, без координат {len(unresolved)}."
        ),
        finished_at=_now(),
        error=None,
        meta=meta,
    )
    return meta


def _run_generation(options: dict) -> None:
    try:
        meta = run_generation(options)
        _set_status(
            running=False,
            state="completed",
            progress=100,
            stage="done",
            message=(
                "Готово: "
                f"совпало {meta['counts']['matched']}, привидений {meta['counts']['ghosts']}, без координат {meta['counts']['unresolved']}."
            ),
            finished_at=_now(),
            error=None,
            meta=meta,
        )
    except Exception as error:
        _log(f"ОШИБКА: {error}")
        _set_status(
            running=False,
            state="failed",
            stage="failed",
            message=str(error)[:1000],
            finished_at=_now(),
            error=str(error)[:2000],
        )


def start_generation(options: dict | None = None) -> dict:
    options = dict(options or {})
    _validate_options(options)
    with _LOCK:
        if _STATUS.get("running"):
            raise GenerationBusy("Генерация уже выполняется. Дождитесь завершения.")
        _STATUS.update(
            running=True,
            state="running",
            progress=0,
            message="Задача принята.",
            started_at=_now(),
            finished_at=None,
            error=None,
            stage="queued",
        )
        _write_json(STATUS_FILE, _STATUS)
        _EXECUTOR.submit(_run_generation, options)
    return {"task": "accepted"}


def read_outputs() -> dict:
    if not PLACES_FILE.is_file():
        raise FileNotFoundError("Карта ещё не генерировалась: нет snm_1859_all.geojson.")
    return {
        "places": _read_json(PLACES_FILE, _empty_collection()),
        "ghosts": _read_json(GHOSTS_FILE, _empty_collection()),
        "nearby": _read_json(NEARBY_FILE, _empty_collection()),
        "meta": _read_json(META_FILE, {}) or {},
        "analytics": _read_json(ANALYTICS_FILE, {}) or {},
        "matches": _read_json(MATCHES_FILE, []) or [],
    }


def read_places() -> dict:
    if not PLACES_FILE.is_file():
        raise FileNotFoundError("Карта ещё не генерировалась: нет snm_1859_all.geojson.")
    return _read_json(PLACES_FILE, _empty_collection())


def read_ghosts() -> dict:
    if not GHOSTS_FILE.is_file():
        raise FileNotFoundError("Карта ещё не генерировалась: нет ghosts.geojson.")
    return _read_json(GHOSTS_FILE, _empty_collection())


def read_nearby() -> dict:
    if not NEARBY_FILE.is_file():
        return _empty_collection()
    return _read_json(NEARBY_FILE, _empty_collection())


def read_meta() -> dict:
    return _read_json(META_FILE, {}) or {}


def read_analytics() -> dict:
    return _read_json(ANALYTICS_FILE, {}) or {}


def read_matches() -> list[dict]:
    payload = _read_json(MATCHES_FILE, []) or []
    return payload if isinstance(payload, list) else []


def read_marks() -> list[dict]:
    marks = _read_json(MARKS_FILE, []) or []
    return marks if isinstance(marks, list) else []


def add_marks(payload: dict | list[dict]) -> list[dict]:
    ensure_dirs()
    items = payload if isinstance(payload, list) else [payload]
    with _LOCK:
        marks = read_marks()
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Отметка должна быть объектом.")
            name = str(item.get("name") or "").strip()
            if not name:
                raise ValueError("У отметки должно быть имя.")
            try:
                lat = float(item.get("lat"))
                lon = float(item.get("lon"))
            except (TypeError, ValueError):
                raise ValueError("Нужны числовые lat и lon.") from None
            if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                raise ValueError("Координаты вне допустимого диапазона.")
            marks.append(
                {
                    "id": f"mark-{int(time.time() * 1000)}-{len(marks)}",
                    "name": name,
                    "lat": lat,
                    "lon": lon,
                    "note": str(item.get("note") or "").strip() or None,
                    "created_at": _now(),
                }
            )
        _write_json(MARKS_FILE, marks)
    return marks


def delete_mark(mark_id: str) -> list[dict]:
    with _LOCK:
        marks = [mark for mark in read_marks() if mark.get("id") != mark_id]
        _write_json(MARKS_FILE, marks)
    return marks


def _parse_bbox(value: str) -> tuple[float, float, float, float]:
    parts = [part.strip() for part in str(value).split(",")]
    if len(parts) != 4:
        raise ValueError("bbox должен содержать четыре числа.")
    try:
        first, second, third, fourth = (float(part) for part in parts)
    except ValueError:
        raise ValueError("bbox должен содержать четыре числа.") from None
    if first > 50:
        south, west, north, east = first, second, third, fourth
    else:
        west, south, east, north = first, second, third, fourth
    if not (-180 <= west < east <= 180):
        raise ValueError("Некорректный порядок долгот в bbox: ожидается west < east.")
    if not (-90 <= south < north <= 90):
        raise ValueError("Некорректный порядок широт в bbox: ожидается south < north.")
    return west, south, east, north


def _overpass_to_geojson(data: dict) -> dict:
    features = []
    for element in data.get("elements") or []:
        tags = element.get("tags") or {}
        if element.get("type") == "way" and element.get("geometry"):
            coordinates = [
                [point["lon"], point["lat"]]
                for point in element["geometry"]
                if point.get("lon") is not None and point.get("lat") is not None
            ]
            if len(coordinates) < 2:
                continue
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": coordinates,
                    },
                    "properties": {
                        "osm_id": element.get("id"),
                        "highway": tags.get("highway"),
                        "name": tags.get("name"),
                        "ref": tags.get("ref"),
                    },
                }
            )
        elif element.get("type") == "node" and tags.get("place"):
            lat = element.get("lat")
            lon = element.get("lon")
            if lat is None or lon is None:
                continue
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [lon, lat],
                    },
                    "properties": {
                        "osm_id": element.get("id"),
                        "place": tags.get("place"),
                        "name": tags.get("name"),
                    },
                }
            )
    return {"type": "FeatureCollection", "features": features}


def roads(bbox: str) -> dict:
    west, south, east, north = _parse_bbox(bbox)
    key = (round(west, 3), round(south, 3), round(east, 3), round(north, 3))
    cached = _ROADS_CACHE.get(key)
    if cached is not None:
        return cached
    query = f"""
[out:json][60];
(
  way["highway"~"^(secondary|tertiary|unclassified|residential)$"]
    ({south},{west},{north},{east});
  node["place"~"^(village|hamlet|town|isolated_dwelling)$"]
    ({south},{west},{north},{east});
  way["waterway"]
    ({south},{west},{north},{east});
);
out geom;
"""
    payload = _overpass(query, timeout=60)
    result = _overpass_to_geojson(payload)
    result["meta"] = {
        "bbox": [west, south, east, north],
        "count": len(result["features"]),
    }
    _ROADS_CACHE.set(key, result)
    return result


def spatial_snapshot(
    bbox: str,
    include_places: bool = True,
    include_roads: bool = True,
    include_water: bool = True,
) -> dict:
    west, south, east, north = _parse_bbox(bbox)
    clauses = []
    if include_roads:
        clauses.append(
            f'way["highway"~"^(secondary|tertiary|unclassified|residential)$"]'
            f'({south},{west},{north},{east});'
        )
    if include_places:
        clauses.append(
            f'node["place"~"^(village|hamlet|town|isolated_dwelling)$"]'
            f'({south},{west},{north},{east});'
        )
    if include_water:
        clauses.append(f'way["waterway"]({south},{west},{north},{east});')
    if not clauses:
        return {
            "type": "FeatureCollection",
            "features": [],
            "meta": {
                "bbox": [west, south, east, north],
                "count": 0,
            },
        }
    query = "[out:json][60];(\n" + "\n".join(clauses) + "\n);\nout geom;"
    payload = _overpass(query, timeout=60)
    result = _overpass_to_geojson(payload)
    result["meta"] = {
        "bbox": [west, south, east, north],
        "count": len(result["features"]),
        "include_places": include_places,
        "include_roads": include_roads,
        "include_water": include_water,
    }
    return result


__all__ = [
    "ANALYTICS_FILE",
    "GenerationBusy",
    "GHOSTS_FILE",
    "GhostMapError",
    "MATCHES_FILE",
    "META_FILE",
    "NEARBY_FILE",
    "PLACES_FILE",
    "ROOT",
    "STATUS_FILE",
    "UYEZDS",
    "VALID_SOURCES",
    "add_marks",
    "delete_mark",
    "read_analytics",
    "read_ghosts",
    "read_marks",
    "read_matches",
    "read_meta",
    "read_nearby",
    "read_outputs",
    "read_places",
    "roads",
    "run_generation",
    "spatial_snapshot",
    "start_generation",
    "status",
]
