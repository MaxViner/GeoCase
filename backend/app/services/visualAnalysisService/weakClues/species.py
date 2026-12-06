"""Расширенный справочник видов: ареалы птиц и деревьев России.

Ареал — свойство вида, а не константа движка гипотез. Поэтому
широтные полосы живут здесь, рядом с подсказками BirdNET и
ботаническим классификатором. Контракт улик и движок читают их
отсюда, а не из зашитых чисел.

Версия ниже расширяет TREE_SPECIES до 50+ древесных и крупных
кустарниковых таксонов, полезных для лесной зоны России.
"""

from __future__ import annotations


# scientific name -> широтная полоса (lat_min, lat_max)
BIRD_RANGES: dict[str, tuple[float, float]] = {
    "Crex crex": (50.0, 62.0),
    "Oriolus oriolus": (48.0, 60.0),
    "Upupa epops": (44.0, 58.0),
    "Luscinia luscinia": (48.0, 62.0),
    "Cuculus canorus": (45.0, 66.0),
    "Alauda arvensis": (42.0, 66.0),
    "Motacilla alba": (40.0, 70.0),
    "Remiz pendulinus": (45.0, 57.0),
    "Acrocephalus paludicola": (48.0, 57.0),
    "Parus major": (43.0, 68.0),
    "Cyanistes caeruleus": (45.0, 61.0),
    "Fringilla coelebs": (44.0, 68.0),
    "Turdus merula": (43.0, 61.0),
    "Turdus pilaris": (45.0, 68.0),
    "Erithacus rubecula": (44.0, 62.0),
    "Phoenicurus phoenicurus": (46.0, 66.0),
    "Ficedula hypoleuca": (46.0, 67.0),
    "Dryocopus martius": (45.0, 68.0),
    "Dendrocopos major": (43.0, 69.0),
    "Sitta europaea": (45.0, 66.0),
    "Garrulus glandarius": (45.0, 61.0),
    "Periparus ater": (47.0, 67.0),
    "Poecile montanus": (50.0, 69.0),
    "Regulus regulus": (48.0, 68.0),
    "Anthus trivialis": (46.0, 68.0),
}

DEFAULT_BIRD_RANGE = (54.0, 60.0)


# 50+ видов деревьев и крупных кустарников лесной зоны России.
# range — полоса широт
# months — феноокно (может быть None)
# narrow — узкоареальный/более сильный ограничитель поиска
TREE_SPECIES: dict[str, dict] = {
    "Pinus sylvestris": {
        "label_ru": "сосна обыкновенная",
        "range": (48.0, 66.0),
        "months": None,
        "narrow": False,
        "note": "песчаные и сухие лесные почвы",
    },
    "Picea abies": {
        "label_ru": "ель европейская",
        "range": (50.0, 66.0),
        "months": None,
        "narrow": False,
        "note": "влажные тенистые леса",
    },
    "Picea obovata": {
        "label_ru": "ель сибирская",
        "range": (52.0, 68.0),
        "months": None,
        "narrow": True,
        "note": "таёжные леса Урала и Сибири",
    },
    "Abies sibirica": {
        "label_ru": "пихта сибирская",
        "range": (51.0, 63.0),
        "months": None,
        "narrow": True,
        "note": "темнохвойная тайга, более континентальные районы",
    },
    "Larix sibirica": {
        "label_ru": "лиственница сибирская",
        "range": (52.0, 68.0),
        "months": None,
        "narrow": True,
        "note": "северо-восток, холодные континентальные леса",
    },
    "Larix gmelinii": {
        "label_ru": "лиственница даурская",
        "range": (55.0, 72.0),
        "months": None,
        "narrow": True,
        "note": "Восточная Сибирь, мерзлотные территории",
    },
    "Pinus sibirica": {
        "label_ru": "сосна кедровая сибирская",
        "range": (51.0, 64.0),
        "months": None,
        "narrow": True,
        "note": "горная и равнинная тайга Сибири",
    },
    "Pinus cembra": {
        "label_ru": "сосна кедровая европейская",
        "range": (48.0, 61.0),
        "months": None,
        "narrow": True,
        "note": "горные леса, локально",
    },
    "Pinus pumila": {
        "label_ru": "кедровый стланик",
        "range": (56.0, 72.0),
        "months": None,
        "narrow": True,
        "note": "субарктика, горы и Дальний Восток",
    },
    "Betula pendula": {
        "label_ru": "берёза повислая",
        "range": (48.0, 68.0),
        "months": None,
        "narrow": False,
        "note": "широкий ареал, слабая улика",
    },
    "Betula pubescens": {
        "label_ru": "берёза пушистая",
        "range": (50.0, 70.0),
        "months": None,
        "narrow": False,
        "note": "сырые леса, болота, севернее берёзы повислой",
    },
    "Betula nana": {
        "label_ru": "берёза карликовая",
        "range": (62.0, 74.0),
        "months": None,
        "narrow": True,
        "note": "тундра и лесотундра",
    },
    "Populus tremula": {
        "label_ru": "осина",
        "range": (48.0, 66.0),
        "months": None,
        "narrow": False,
        "note": "смешанные и лиственные леса",
    },
    "Populus nigra": {
        "label_ru": "тополь чёрный",
        "range": (45.0, 60.0),
        "months": None,
        "narrow": False,
        "note": "поймы крупных рек",
    },
    "Populus alba": {
        "label_ru": "тополь белый",
        "range": (44.0, 58.0),
        "months": None,
        "narrow": True,
        "note": "южные поймы и долины рек",
    },
    "Tilia cordata": {
        "label_ru": "липа мелколистная",
        "range": (48.0, 61.0),
        "months": [6, 7],
        "narrow": True,
        "note": "широколиственные леса и старые посадки",
    },
    "Tilia platyphyllos": {
        "label_ru": "липа крупнолистная",
        "range": (45.0, 58.0),
        "months": [6, 7],
        "narrow": True,
        "note": "юго-запад, старые парки и широколиственные леса",
    },
    "Quercus robur": {
        "label_ru": "дуб черешчатый",
        "range": (46.0, 60.0),
        "months": None,
        "narrow": True,
        "note": "юг лесной зоны, старые усадьбы",
    },
    "Quercus petraea": {
        "label_ru": "дуб скальный",
        "range": (44.0, 56.0),
        "months": None,
        "narrow": True,
        "note": "локально на юго-западе и в горах",
    },
    "Acer platanoides": {
        "label_ru": "клён остролистный",
        "range": (48.0, 61.0),
        "months": None,
        "narrow": True,
        "note": "широколиственные леса и города",
    },
    "Acer campestre": {
        "label_ru": "клён полевой",
        "range": (45.0, 56.0),
        "months": None,
        "narrow": True,
        "note": "лесостепь, южные дубравы",
    },
    "Acer tataricum": {
        "label_ru": "клён татарский",
        "range": (45.0, 56.0),
        "months": None,
        "narrow": True,
        "note": "лесостепь, опушки, овраги",
    },
    "Fraxinus excelsior": {
        "label_ru": "ясень обыкновенный",
        "range": (46.0, 59.0),
        "months": None,
        "narrow": True,
        "note": "широколиственные леса, плодородные почвы",
    },
    "Ulmus glabra": {
        "label_ru": "вяз шершавый",
        "range": (46.0, 60.0),
        "months": None,
        "narrow": True,
        "note": "влажные овраги, широколиственные леса",
    },
    "Ulmus laevis": {
        "label_ru": "вяз гладкий",
        "range": (45.0, 59.0),
        "months": None,
        "narrow": True,
        "note": "пойменные и сырые широколиственные леса",
    },
    "Ulmus minor": {
        "label_ru": "вяз малый",
        "range": (44.0, 56.0),
        "months": None,
        "narrow": True,
        "note": "южные районы, байрачные и пойменные леса",
    },
    "Alnus glutinosa": {
        "label_ru": "ольха чёрная",
        "range": (46.0, 61.0),
        "months": None,
        "narrow": False,
        "note": "сырые поймы, низины, заболоченные леса",
    },
    "Alnus incana": {
        "label_ru": "ольха серая",
        "range": (49.0, 67.0),
        "months": None,
        "narrow": False,
        "note": "ручьи, овраги, влажные вторичные леса",
    },
    "Salix alba": {
        "label_ru": "ива белая",
        "range": (45.0, 62.0),
        "months": None,
        "narrow": False,
        "note": "поймы и берега водоёмов",
    },
    "Salix caprea": {
        "label_ru": "ива козья",
        "range": (48.0, 68.0),
        "months": [4, 5],
        "narrow": False,
        "note": "опушки, вырубки, сырые места",
    },
    "Salix fragilis": {
        "label_ru": "ива ломкая",
        "range": (45.0, 61.0),
        "months": None,
        "narrow": False,
        "note": "берега рек и прудов",
    },
    "Salix pentandra": {
        "label_ru": "ива пятитычинковая",
        "range": (50.0, 67.0),
        "months": None,
        "narrow": False,
        "note": "болотистые и северные сырые местообитания",
    },
    "Sorbus aucuparia": {
        "label_ru": "рябина обыкновенная",
        "range": (48.0, 68.0),
        "months": [5, 6],
        "narrow": False,
        "note": "опушки, смешанные леса, вырубки",
    },
    "Padus avium": {
        "label_ru": "черёмуха обыкновенная",
        "range": (48.0, 66.0),
        "months": [5, 6],
        "narrow": False,
        "note": "сырые леса, овраги, поймы",
    },
    "Prunus spinosa": {
        "label_ru": "тёрн",
        "range": (44.0, 57.0),
        "months": [4, 5],
        "narrow": True,
        "note": "лесостепь, опушки, кустарниковые склоны",
    },
    "Malus sylvestris": {
        "label_ru": "яблоня лесная",
        "range": (45.0, 58.0),
        "months": [5, 6],
        "narrow": True,
        "note": "широколиственные леса, опушки, старые сады",
    },
    "Pyrus pyraster": {
        "label_ru": "груша лесная",
        "range": (44.0, 56.0),
        "months": [4, 5],
        "narrow": True,
        "note": "лесостепные дубравы и опушки",
    },
    "Corylus avellana": {
        "label_ru": "лещина обыкновенная",
        "range": (46.0, 61.0),
        "months": [4, 5],
        "narrow": True,
        "note": "подлесок широколиственных и смешанных лесов",
    },
    "Euonymus verrucosus": {
        "label_ru": "бересклет бородавчатый",
        "range": (46.0, 58.0),
        "months": None,
        "narrow": True,
        "note": "подлесок дубрав и липняков",
    },
    "Euonymus europaeus": {
        "label_ru": "бересклет европейский",
        "range": (45.0, 57.0),
        "months": None,
        "narrow": True,
        "note": "широколиственные леса и опушки",
    },
    "Viburnum opulus": {
        "label_ru": "калина обыкновенная",
        "range": (46.0, 64.0),
        "months": [5, 6],
        "narrow": False,
        "note": "сырые леса, опушки, поймы",
    },
    "Sambucus racemosa": {
        "label_ru": "бузина красная",
        "range": (48.0, 64.0),
        "months": [5, 6],
        "narrow": False,
        "note": "овраги, сырые леса, вторичные местообитания",
    },
    "Sambucus nigra": {
        "label_ru": "бузина чёрная",
        "range": (44.0, 56.0),
        "months": [5, 6],
        "narrow": True,
        "note": "юго-запад, широколиственные леса и поселения",
    },
    "Juniperus communis": {
        "label_ru": "можжевельник обыкновенный",
        "range": (50.0, 68.0),
        "months": None,
        "narrow": False,
        "note": "сухие боры, опушки, песчаные и каменистые места",
    },
    "Taxus baccata": {
        "label_ru": "тис ягодный",
        "range": (43.0, 56.0),
        "months": None,
        "narrow": True,
        "note": "реликтовые и горные леса, очень локален",
    },
    "Ilex aquifolium": {
        "label_ru": "падуб остролистный",
        "range": (43.0, 46.0),
        "months": None,
        "narrow": True,
        "note": "Черноморское побережье, очень локально",
    },
    "Fagus sylvatica": {
        "label_ru": "бук лесной",
        "range": (44.0, 49.0),
        "months": None,
        "narrow": True,
        "note": "Кавказ и крайний юго-запад",
    },
    "Carpinus betulus": {
        "label_ru": "граб обыкновенный",
        "range": (44.0, 51.0),
        "months": None,
        "narrow": True,
        "note": "Кавказ и юго-западные широколиственные леса",
    },
    "Carpinus orientalis": {
        "label_ru": "граб восточный",
        "range": (43.0, 47.0),
        "months": None,
        "narrow": True,
        "note": "Крым, Кавказ, сухие южные склоны",
    },
    "Aesculus hippocastanum": {
        "label_ru": "каштан конский",
        "range": (43.0, 56.0),
        "months": [5, 6],
        "narrow": True,
        "note": "чаще посадки, парки и города, слабее как лесная улика",
    },
    "Castanea sativa": {
        "label_ru": "каштан посевной",
        "range": (43.0, 46.0),
        "months": None,
        "narrow": True,
        "note": "Черноморское побережье Кавказа, локально",
    },
    "Robinia pseudoacacia": {
        "label_ru": "робиния ложноакациевая",
        "range": (43.0, 56.0),
        "months": [5, 6],
        "narrow": False,
        "note": "широко высаживается, часто одичавшая, антропогенный след",
    },
    "Crataegus monogyna": {
        "label_ru": "боярышник однопестичный",
        "range": (44.0, 56.0),
        "months": [5, 6],
        "narrow": True,
        "note": "лесостепь, опушки, кустарниковые сообщества",
    },
    "Crataegus sanguinea": {
        "label_ru": "боярышник кроваво-красный",
        "range": (50.0, 62.0),
        "months": [5, 6],
        "narrow": True,
        "note": "Сибирь и восток европейской части",
    },
    "Rhamnus cathartica": {
        "label_ru": "крушина слабительная",
        "range": (45.0, 58.0),
        "months": None,
        "narrow": True,
        "note": "известковые склоны, опушки, дубравы",
    },
    "Frangula alnus": {
        "label_ru": "крушина ломкая",
        "range": (47.0, 64.0),
        "months": None,
        "narrow": False,
        "note": "сырые леса, болота, подлесок",
    },
    "Lonicera xylosteum": {
        "label_ru": "жимолость обыкновенная",
        "range": (48.0, 62.0),
        "months": [5, 6],
        "narrow": False,
        "note": "подлесок смешанных и широколиственных лесов",
    },
    "Duschekia fruticosa": {
        "label_ru": "ольховник кустарниковый",
        "range": (56.0, 72.0),
        "months": None,
        "narrow": True,
        "note": "север и восток, берега рек, горные долины",
    },
    "Chosenia arbutifolia": {
        "label_ru": "чозения",
        "range": (55.0, 70.0),
        "months": None,
        "narrow": True,
        "note": "Дальний Восток и Восточная Сибирь, галечные поймы рек",
    },
    "Alnus hirsuta": {
        "label_ru": "ольха волосистая",
        "range": (47.0, 55.0),
        "months": None,
        "narrow": True,
        "note": "Дальний Восток, сырые леса и долины рек",
    },
    "Juglans mandshurica": {
        "label_ru": "орех маньчжурский",
        "range": (43.0, 50.0),
        "months": None,
        "narrow": True,
        "note": "юг Дальнего Востока, широколиственные леса",
    },
    "Phellodendron amurense": {
        "label_ru": "бархат амурский",
        "range": (43.0, 49.0),
        "months": None,
        "narrow": True,
        "note": "Амурский регион и Приморье",
    },
    "Acer ukurunduense": {
        "label_ru": "клён жёлтый",
        "range": (43.0, 51.0),
        "months": None,
        "narrow": True,
        "note": "Дальний Восток, влажные горные леса",
    },
    "Acer mono": {
        "label_ru": "клён мелколистный",
        "range": (43.0, 51.0),
        "months": None,
        "narrow": True,
        "note": "Дальний Восток, смешанные и широколиственные леса",
    },
    "Tilia amurensis": {
        "label_ru": "липа амурская",
        "range": (43.0, 52.0),
        "months": [6, 7],
        "narrow": True,
        "note": "Дальний Восток, неморальные леса",
    },
    "Betula davurica": {
        "label_ru": "берёза даурская",
        "range": (47.0, 56.0),
        "months": None,
        "narrow": True,
        "note": "Забайкалье и Дальний Восток",
    },
    "Quercus mongolica": {
        "label_ru": "дуб монгольский",
        "range": (42.0, 51.0),
        "months": None,
        "narrow": True,
        "note": "Дальний Восток, сухие и светлые широколиственные леса",
    },
    "Maackia amurensis": {
        "label_ru": "маакия амурская",
        "range": (42.0, 49.0),
        "months": [6, 7],
        "narrow": True,
        "note": "Амур и Приморье, долинные леса",
    },
    "Abies nephrolepis": {
        "label_ru": "пихта белокорая",
        "range": (42.0, 52.0),
        "months": None,
        "narrow": True,
        "note": "Дальний Восток, горные хвойные леса",
    },
    "Picea ajanensis": {
        "label_ru": "ель аянская",
        "range": (45.0, 60.0),
        "months": None,
        "narrow": True,
        "note": "Охотоморье и Дальний Восток",
    },
}


def bird_range(scientific: str | None) -> list[float]:
    """Широтная полоса вида птицы."""

    low, high = BIRD_RANGES.get(
        str(scientific or ""),
        DEFAULT_BIRD_RANGE,
    )

    return [float(low), float(high)]


def tree_hint(scientific: str | None) -> dict | None:
    return TREE_SPECIES.get(str(scientific or ""))


def tree_range(scientific: str | None) -> list[float] | None:
    hint = tree_hint(scientific)

    if not hint:
        return None

    low, high = hint["range"]

    return [float(low), float(high)]


__all__ = [
    "BIRD_RANGES",
    "DEFAULT_BIRD_RANGE",
    "TREE_SPECIES",
    "bird_range",
    "tree_hint",
    "tree_range",
]