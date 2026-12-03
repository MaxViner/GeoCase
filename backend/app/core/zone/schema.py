"""Единый интерфейс зоны: polygon | band | curve | point.

TZ_ZONE_CHANNELS §2 требует, чтобы канал отвечал геометрией, а не
процентом. Модуль нормализует такую геометрию и умеет строить её из
уже существующей улики ``location_evidence`` — старый контракт
``implies`` при этом не ломается.

Канонический вид зоны::

    {
        "id": "z1",
        "kind": "polygon" | "band" | "curve" | "point",
        "geometry": {...},          # GeoJSON / band / point / curve params
        "time_window": [iso, iso] | None,
        "confidence": 0.0..1.0,
        "source_table": "gbif:Padus avium",
        "implies": {...},           # обратная совместимость
        "hard": False,              # True только GPS / валидированный км-столб
        "label": "...",
    }
"""

from __future__ import annotations

ZONE_KINDS = frozenset({"polygon", "band", "curve", "point"})


def _number(value):
    try:
        number = float(value)

    except (TypeError, ValueError):
        return None

    return number


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def band_geometry(region) -> dict | None:
    """Привести регион к ``{lat_min, lat_max, lon_min?, lon_max?}``.

    Поддерживаются оба старых вида: ``[lat_min, lat_max]`` и
    ``[lat_min, lat_max, lon_min, lon_max]``/dict.
    """

    if isinstance(region, dict):
        lat_min = _number(region.get("lat_min"))
        lat_max = _number(region.get("lat_max"))
        lon_min = _number(region.get("lon_min"))
        lon_max = _number(region.get("lon_max"))

    elif isinstance(region, (list, tuple)) and len(region) >= 4:
        lat_min = _number(region[0])
        lat_max = _number(region[1])
        lon_min = _number(region[2])
        lon_max = _number(region[3])

    elif isinstance(region, (list, tuple)) and len(region) >= 2:
        lat_min = _number(region[0])
        lat_max = _number(region[1])
        lon_min = lon_max = None

    else:
        return None

    if lat_min is None or lat_max is None:
        return None

    result = {
        "lat_min": min(lat_min, lat_max),
        "lat_max": max(lat_min, lat_max),
    }

    if lon_min is not None and lon_max is not None:
        result["lon_min"] = min(lon_min, lon_max)
        result["lon_max"] = max(lon_min, lon_max)

    return result


def _same_region(left: dict | None, right: dict | None) -> bool:
    """Совпадают ли полосы (для отсева априорной зоны)."""

    if not left or not right:
        return False

    for key in ("lat_min", "lat_max"):
        if left.get(key) is None or right.get(key) is None:
            return False

        if abs(float(left[key]) - float(right[key])) > 1e-9:
            return False

    # Долгота сравнивается только когда она известна у обеих сторон:
    # полоса без долготы и априор с долготой — одна и та же полоса.
    left_has_lon = left.get("lon_min") is not None and left.get("lon_max") is not None
    right_has_lon = right.get("lon_min") is not None and right.get("lon_max") is not None

    if left_has_lon and right_has_lon:
        for key in ("lon_min", "lon_max"):
            if abs(float(left[key]) - float(right[key])) > 1e-9:
                return False

    return True


def _infer_kind(geometry) -> str | None:
    if not isinstance(geometry, dict):
        return None

    if geometry.get("type") in ("Polygon", "MultiPolygon"):
        return "polygon"

    if "lat" in geometry and "lon" in geometry:
        return "point"

    if "lat_min" in geometry and "lat_max" in geometry:
        return "band"

    if "band" in geometry or "polygon" in geometry or "family" in geometry:
        return "curve"

    return None


def normalize_zone(raw: dict, *, context: dict | None = None) -> dict | None:
    """Привести зону к каноническому виду или вернуть ``None``."""

    if not isinstance(raw, dict):
        return None

    geometry = raw.get("geometry")

    if not isinstance(geometry, dict):
        # Старый вид: зона задана регионом.
        geometry = band_geometry(raw.get("region"))

    if not isinstance(geometry, dict):
        return None

    kind = str(raw.get("kind") or "").strip().casefold()

    if kind not in ZONE_KINDS:
        kind = _infer_kind(geometry) or ""

    if kind not in ZONE_KINDS:
        return None

    time_window = raw.get("time_window")

    if not isinstance(time_window, (list, tuple)) or len(time_window) < 2:
        time_window = None

    else:
        time_window = [str(time_window[0]), str(time_window[1])]

    confidence = _number(raw.get("confidence"))

    if confidence is None:
        confidence = 0.3

    source = str(
        raw.get("source_table")
        or (raw.get("details") or {}).get("source_table")
        or ""
    ).strip()

    return {
        "id": str(raw.get("id") or ""),
        "kind": kind,
        "geometry": geometry,
        "time_window": time_window,
        "confidence": round(_clamp(confidence, 0.0, 1.0), 3),
        "source_table": source or kind,
        "implies": dict(raw.get("implies") or {}),
        "hard": bool(raw.get("hard")),
        "label": str(raw.get("label") or kind),
    }


def _source_table(type_name: str, details: dict) -> str:
    explicit = str(details.get("source_table") or "").strip()

    if explicit:
        return explicit

    subject = (
        details.get("scientific")
        or details.get("species")
        or details.get("phase")
        or details.get("road_ref")
        or ""
    )

    return f"{type_name}:{subject}".rstrip(":")


def _is_prior_region(region: dict | None, context: dict | None) -> bool:
    if not region or not isinstance(context, dict):
        return False

    prior = band_geometry(context.get("region"))

    return _same_region(region, prior)


def zone_from_evidence(ev: dict, context: dict | None = None) -> dict | None:
    """Построить зону из улики, если улика несёт геометрию.

    Пока поддержаны каналы, которые уже дают регион/точку:
    GPS, км-столб, фенология, птицы, деревья и явная ``details.zone``.
    Остальные каналы (солнце, OCR-регионы, покров) добавляются в P1/P2.
    """

    if not isinstance(ev, dict):
        return None

    type_name = str(ev.get("type") or ev.get("kind") or "").strip()
    details = ev.get("details") or {}
    implies = ev.get("implies") or {}

    explicit = details.get("zone") or implies.get("zone")

    if isinstance(explicit, dict):
        zone = normalize_zone(
            {
                **explicit,
                "implies": explicit.get("implies") or implies,
            },
            context=context,
        )

        if zone:
            return zone

    confidence = ev.get("weight")
    confidence = confidence if confidence is not None else ev.get("confidence")
    time_window = implies.get("time") or details.get("date_window")
    label = str(ev.get("label") or type_name or "зона")
    hard = type_name == "coordinates" or (
        details.get("validation") == "confirmed"
        and type_name in ("km_post", "km_post_match")
    )

    # Точка: GPS или подтверждённый км-столб.
    lat = _number(details.get("latitude"))
    lon = _number(details.get("longitude"))

    if lat is None:
        lat = _number(implies.get("lat"))

    if lon is None:
        lon = _number(implies.get("lon"))

    if lat is not None and lon is not None and type_name in (
        "coordinates",
        "km_post",
        "km_post_match",
    ):
        radius = _number(details.get("accuracy_km"))
        radius = radius if radius is not None else 5.0

        return normalize_zone(
            {
                "kind": "point",
                "geometry": {
                    "lat": lat,
                    "lon": lon,
                    "radius_km": radius,
                },
                "time_window": time_window,
                "confidence": confidence,
                "source_table": _source_table(type_name, details),
                "implies": implies,
                "hard": hard,
                "label": label,
            },
            context=context,
        )

    # Полигон: канал уже прислал GeoJSON.
    geometry = details.get("zone_geometry") or implies.get("geometry")

    if isinstance(geometry, dict):
        zone = normalize_zone(
            {
                "kind": "polygon",
                "geometry": geometry,
                "time_window": time_window,
                "confidence": confidence,
                "source_table": _source_table(type_name, details),
                "implies": implies,
                "hard": hard,
                "label": label,
            },
            context=context,
        )

        if zone:
            return zone

    # Полоса: фенология, птицы, деревья и прочие каналы с implies.region.
    region = band_geometry(implies.get("region"))

    if region is None or _is_prior_region(region, context):
        return None

    return normalize_zone(
        {
            "kind": "band",
            "geometry": region,
            "time_window": time_window,
            "confidence": confidence,
            "source_table": _source_table(type_name, details),
            "implies": implies,
            "hard": hard,
            "label": label,
        },
        context=context,
    )


__all__ = [
    "ZONE_KINDS",
    "band_geometry",
    "normalize_zone",
    "zone_from_evidence",
]
