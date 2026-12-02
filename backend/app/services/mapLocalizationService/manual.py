"""Ручные правки полей карты как улики движка.

Пользователь может поправить регион, км-столбы, полосу широт, окно
даты или страну. Правка не молчаливая: она превращается в улику в
формате ``location_evidence`` с пониженным весом и пометкой
``manual``. Движок гипотез учитывает такую улику, а отчёт явно
показывает, что версия места пришла от человека.
"""

from __future__ import annotations

from app.services.mapLocalizationService.geo_utils import (
    bbox_of,
    number,
)


# Ручная улика не должна перебивать измеренные каналы: она задаёт
# направление проверки, а не подменяет данные видео.
MANUAL_WEIGHT = 0.25
MANUAL_PLACE_WEIGHT = 0.3
MANUAL_ROAD_WEIGHT = 0.35


def manual_evidence(
    values: dict,
    sources: dict | None = None,
    geo: dict | None = None,
) -> list[dict]:
    """Собрать улики из полей, которые пользователь изменил вручную."""

    values = values if isinstance(values, dict) else {}
    sources = sources if isinstance(sources, dict) else {}
    geo = geo if isinstance(geo, dict) else {}
    items: list[dict] = []

    def add(
        kind: str,
        label: str,
        text: str,
        implies: dict,
        details: dict,
        weight: float,
    ) -> None:
        items.append({
            "kind": kind,
            "type": kind,
            "label": label,
            "text": text[:300],
            "observed": text[:300],
            "confidence": weight,
            "weight": weight,
            "cluster_id": None,
            "implies": implies,
            "country_hints": {},
            "start": 0.0,
            "end": 0.0,
            "artifact": None,
            "frame_artifact": None,
            "details": {
                **details,
                "manual": True,
                "source": "user",
            },
        })

    region = values.get("region_query")

    if region and sources.get("region_query") == "user":
        text = str(
            region.get("text") if isinstance(region, dict) else region
        ).strip()

        if text:
            implies = {"text": text}
            bbox = bbox_of(geo.get("geocoded_region"))

            if bbox:
                # Административная граница → полоса широт для движка.
                implies["region"] = [bbox[1], bbox[3]]

            latitude = number(
                region.get("lat") if isinstance(region, dict) else None
            )
            longitude = number(
                region.get("lon") if isinstance(region, dict) else None
            )

            if latitude is not None and longitude is not None:
                implies["lat"] = latitude
                implies["lon"] = longitude

            add(
                "place_name",
                "Регион выбран вручную",
                f"Ручная правка: регион «{text}»",
                implies,
                {
                    "field": "region_query",
                    "validation": "manual",
                    "precision": (
                        region.get("precision")
                        if isinstance(region, dict)
                        else None
                    ),
                },
                MANUAL_PLACE_WEIGHT,
            )

    posts = values.get("road_posts")

    if sources.get("road_posts") == "user" and isinstance(posts, list):
        for post in posts[:4]:
            if not isinstance(post, dict):
                continue

            road_ref = post.get("road_ref")
            km = number(post.get("km"))

            if not road_ref and km is None:
                continue

            raw = str(post.get("raw") or "").strip() or ", ".join(
                part for part in (
                    str(road_ref or ""),
                    f"{km:g} км" if km is not None else "",
                )
                if part
            )

            add(
                "km_post",
                "Км-столб указан вручную",
                f"Ручная правка: км-столб «{raw}»",
                {
                    "road_ref": road_ref,
                    "km": km,
                },
                {"field": "road_posts"},
                MANUAL_ROAD_WEIGHT,
            )

    band = values.get("latitude_band")

    if sources.get("latitude_band") == "user" and band:
        add(
            "manual_band",
            "Полоса широт задана вручную",
            (
                "Ручная правка: полоса широт "
                f"{band[0]:g}–{band[1]:g}° с.ш."
            ),
            {"region": [band[0], band[1]]},
            {"field": "latitude_band"},
            MANUAL_WEIGHT,
        )

    window = values.get("date_window")

    if sources.get("date_window") == "user" and isinstance(
        window,
        (list, tuple),
    ) and len(window) >= 2:
        add(
            "manual_date",
            "Окно даты задано вручную",
            (
                "Ручная правка: окно даты "
                f"{window[0]}…{window[1]}"
            ),
            {"time": [str(window[0]), str(window[1])]},
            {"field": "date_window"},
            MANUAL_WEIGHT,
        )

    country = values.get("country")

    if sources.get("country") == "user" and country:
        name = (
            country.get("name") or country.get("code")
            if isinstance(country, dict)
            else str(country)
        )
        add(
            "manual_country",
            "Страна выбрана вручную",
            f"Ручная правка: страна «{name}»",
            {},
            {"field": "country"},
            MANUAL_WEIGHT,
        )

    places = values.get("place_queries")

    if sources.get("place_queries") == "user" and isinstance(places, list):
        for place in places[:4]:
            if not isinstance(place, dict):
                continue

            text = str(place.get("text") or "").strip()

            if not text:
                continue

            implies = {"text": text}
            latitude = number(place.get("lat"))
            longitude = number(place.get("lon"))

            if latitude is not None and longitude is not None:
                implies["lat"] = latitude
                implies["lon"] = longitude

            add(
                "place_name",
                "Место указано вручную",
                f"Ручная правка: место «{text}»",
                implies,
                {
                    "field": "place_queries",
                    "validation": "manual",
                },
                MANUAL_PLACE_WEIGHT,
            )

    return items


__all__ = ["manual_evidence", "MANUAL_WEIGHT"]
