"""Словарь географических улик для zero-shot детекции.

Grounding DINO получает не «все объекты», а только те, по которым
можно опознать место. Поэтому словарь короткий и сформулирован как
промпт геопривязки: дом с мезонином, характерная группа деревьев,
фрагмент знака, остатки фундамента и т. п.

Для каждой улики хранится русское название, тип и базовый приоритет.
Приоритет — это не уверенность модели, а ценность признака для
поиска координат: «дом с мезонином» важнее «столба ЛЭП».
"""

from __future__ import annotations

import re


# Порядок совпадает с промптом из ТЗ. Менять его можно, но тогда
# изменится и текст, который уходит в Grounding DINO.
CLUE_DICTIONARY: tuple[dict, ...] = (
    {
        "label": "old wooden house with mezzanine",
        "label_ru": "Старый деревянный дом с мезонином",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Деревянный дом с мезонином: характерный силуэт крыши, "
            "окна и балкон помогают найти это место на старых картах "
            "и спутниковых снимках."
        ),
    },
    {
        "label": "exposed brickwork",
        "label_ru": "Открытая кирпичная кладка",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Фрагмент открытой кирпичной кладки: цвет и перевязка "
            "могут указать на старую постройку или фундамент."
        ),
    },
    {
        "label": "wooden balcony with columns",
        "label_ru": "Деревянный балкон с колоннами",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Деревянный балкон с колоннами — редкая архитектурная "
            "деталь, удобная для визуального сопоставления."
        ),
    },
    {
        "label": "boarded-up windows",
        "label_ru": "Забитые окна",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Забитые окна указывают на заброшенное или законсервированное "
            "строение; рисунок досок может быть уникальным."
        ),
    },
    {
        "label": "wooden shutters",
        "label_ru": "Деревянные ставни",
        "type": "building_ruin",
        "match_priority": "medium",
        "description": (
            "Деревянные ставни помогают отличить жилой дом от сарая "
            "и уточнить ориентацию фасада."
        ),
    },
    {
        "label": "distinctive tree group",
        "label_ru": "Характерная группа деревьев",
        "type": "natural_landmark",
        "match_priority": "high",
        "description": (
            "Группа деревьев с запоминающимся расположением или наклоном "
            "стволов — естественный ориентир, который виден на снимках "
            "разных лет."
        ),
    },
    {
        "label": "isolated tall tree with bent trunk",
        "label_ru": "Одинокое высокое дерево с изогнутым стволом",
        "type": "natural_landmark",
        "match_priority": "high",
        "description": (
            "Одинокое дерево с изогнутым стволом — сильный точечный "
            "ориентир; проверьте его тень и соседние просеки."
        ),
    },
    {
        "label": "road sign or post",
        "label_ru": "Дорожный знак или столб",
        "type": "signage",
        "match_priority": "medium",
        "description": (
            "Дорожный знак или столб может нести текст, номер дороги "
            "или указатель направления; полезен для сужения района."
        ),
    },
    {
        "label": "metal utility pole",
        "label_ru": "Металлическая опора ЛЭП",
        "type": "infrastructure",
        "match_priority": "low",
        "description": (
            "Металлическая опора ЛЭП — слабая улика: такие опоры "
            "типовые и редко позволяют опознать конкретное место."
        ),
    },
    {
        "label": "collapsed fence post",
        "label_ru": "Упавший столб ограды",
        "type": "infrastructure",
        "match_priority": "low",
        "description": (
            "Упавший столб ограды — слабая улика; полезен только "
            "вместе с линией забора или дорогой."
        ),
    },
    {
        "label": "remnants of foundation in grass",
        "label_ru": "Остатки фундамента в траве",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Остатки фундамента в траве — прямой признак исчезнувшего "
            "строения; сравните контур с историческими картами."
        ),
    },
    {
        "label": "old stone path",
        "label_ru": "Старая каменная дорожка",
        "type": "terrain_trace",
        "match_priority": "medium",
        "description": (
            "Старая каменная дорожка может сохраниться на местности "
            "и читаться на спутнике как светлая линия."
        ),
    },
    {
        "label": "overgrown ditch",
        "label_ru": "Зарастающая канава",
        "type": "terrain_trace",
        "match_priority": "medium",
        "description": (
            "Зарастающая канава — след мелиорации или старой дороги; "
            "хорошо видна на снимках с низким солнцем."
        ),
    },
    {
        "label": "road embankment or cutting",
        "label_ru": "Дорожная насыпь или выемка",
        "type": "road_shape",
        "match_priority": "medium",
        "description": (
            "Свежая или давно существующая насыпь/выемка вдоль дороги: "
            "след подсыпки, расширения или изменения профиля. Помогает "
            "понять, шла ли современная трасса по старой улице или "
            "чуть в стороне от неё."
        ),
    },
    {
        "label": "road junction or side road",
        "label_ru": "Примыкание или съезд с дороги",
        "type": "road_shape",
        "match_priority": "high",
        "description": (
            "Т-образное примыкание, съезд или развилка — сильный "
            "топологический ориентир: хорошо читается на спутнике "
            "и на старых картах. Вместе с числом дворов задаёт "
            "очень узкий класс кандидатов."
        ),
    },
    {
        "label": "large boulders or stones on ground",
        "label_ru": "Крупные камни или валуны на земле",
        "type": "building_ruin",
        "match_priority": "medium",
        "description": (
            "Отдельные крупные камни и валуны на поверхности — часто "
            "остатки фундаментов, межевых знаков или вывал из old "
            "уложений. Вместе с дорогой и следами поселения указывают "
            "на бывшую застройку."
        ),
    },
    {
        "label": "overgrown clearing with rectangular outline",
        "label_ru": "Заросшая площадка с прямоугольным контуром",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Прямоугольная поляна или светлое пятно в лесу/кустарнике "
            "— классический след фундамента или бывшей усадьбы. На "
            "спутнике читается как геометрическая аномалия растительности."
        ),
    },
    {
        "label": "abandoned village site near road",
        "label_ru": "Заброженное поселение у дороги",
        "type": "settlement_trace",
        "match_priority": "high",
        "description": (
            "Совокупность следов бывшей деревни: поляна, остатки "
            "фундаментов, единичные деревья бывшего сада, подъезжающая "
            "дорога. Сильный признак исчезнувшего населённого пункта."
        ),
    },
    {
        "label": "old fruit trees among wild growth",
        "label_ru": "Старые плодовые деревья среди дикорослей",
        "type": "settlement_trace",
        "match_priority": "medium",
        "description": (
            "Яблони, вишни, груши или сирень среди молодой поросли — "
            "надёжный маркер бывшего жилья; живут десятилетиями после "
            "исчезновения деревни."
        ),
    },
    {
        "label": "birch and mixed forest",
        "label_ru": "Берёзово-смешанный лес",
        "type": "flora",
        "match_priority": "low",
        "description": (
            "Берёзово-осиновый или берёзово-еловой лес — типичен для "
            "Нечерноземья и северо-запада средней полосы. Сам по себе "
            "не привязывает к месту, но отбрасывает открытые степные "
            "районы."
        ),
    },
    {
        "label": "industrial chimney or tower",
        "label_ru": "Промышленная труба или башня",
        "type": "industrial",
        "match_priority": "high",
        "description": (
            "Промышленная труба или башня — заметный вертикальный "
            "ориентир, который часто есть на старых снимках."
        ),
    },
    {
        "label": "unique rock formation",
        "label_ru": "Необычное скальное образование",
        "type": "natural_landmark",
        "match_priority": "high",
        "description": (
            "Необычное скальное образование — уникальный природный "
            "ориентир; проверьте его форму и тень на карте."
        ),
    },
    {
        "label": "water body edge",
        "label_ru": "Берег водоёма",
        "type": "water",
        "match_priority": "medium",
        "description": (
            "Берег водоёма помогает привязать кадр к реке, озеру "
            "или пруду; важен изгиб береговой линии."
        ),
    },
    {
        "label": "bridge abutment",
        "label_ru": "Устой моста",
        "type": "bridge",
        "match_priority": "high",
        "description": (
            "Устой моста — прочная конструкция, которая переживает "
            "сам мост; удобна для сопоставления с картами."
        ),
    },
    {
        "label": "kilometer post",
        "label_ru": "Километровый столб",
        "type": "infrastructure",
        "match_priority": "high",
        "description": (
            "Километровый столб с номером дороги и километром — "
            "самая сильная инфраструктурная улика: OCR номера "
            "сужает поиск до нескольких дорожных кандидатов."
        ),
    },
    {
        "label": "utility pole",
        "label_ru": "Опора ЛЭП или связи",
        "type": "infrastructure",
        "match_priority": "low",
        "description": (
            "Опора ЛЭП или связи: деревянная или железобетонная "
            "(СВ-95, СВ-105). Плотность опор помогает калибровать "
            "одометрию, но сама по себе место не определяет."
        ),
    },
    {
        "label": "culvert",
        "label_ru": "Водопропускная труба",
        "type": "infrastructure",
        "match_priority": "medium",
        "description": (
            "Водопропускная труба под дорогой — типовой элемент, "
            "но её расположение и оголовок помогают привязать "
            "участок дороги."
        ),
    },
    {
        "label": "guardrail",
        "label_ru": "Дорожное ограждение",
        "type": "infrastructure",
        "match_priority": "medium",
        "description": (
            "Барьерное ограждение и его стойки — признак класса "
            "дороги и опасного участка; полезно вместе с километровым "
            "столбом."
        ),
    },
    {
        "label": "asphalt road or dirt road",
        "label_ru": "Асфальтовая или грунтовая дорога",
        "type": "terrain_trace",
        "match_priority": "medium",
        "description": (
            "Дорога или плотный грунт пересекает кадр. Даже поперечная "
            "полоса без линии схода полезна: она задаёт придорожную "
            "застройку и направление проверки."
        ),
    },
    {
        "label": "ruined house or wall remains",
        "label_ru": "Остатки дома или стены",
        "type": "building_ruin",
        "match_priority": "high",
        "description": (
            "Остатки дома, стены или кладки рядом с растительностью и "
            "открытой землёй — признак заброшенного строения, а не "
            "действующего жилья."
        ),
    },
    {
        "label": "open ground with stones",
        "label_ru": "Открытая земля с камнями",
        "type": "terrain_trace",
        "match_priority": "low",
        "description": (
            "Открытая земля и камни описывают придорожный ландшафт; "
            "сами по себе это слабая улика, но вместе с дорогой и "
            "остатками строения она полезна."
        ),
    },
    # Агропейзаж и культуры-индикаторы (ТЗ 3.2, 5.3).
    {
        "label": "vineyard rows",
        "label_ru": "Ряды виноградника",
        "type": "crop_indicator",
        "match_priority": "high",
        "description": (
            "Ряды виноградника — южный индикатор: промышленное "
            "виноградарство в России южнее ~55° с.ш."
        ),
    },
    {
        "label": "sunflower field",
        "label_ru": "Поле подсолнуха",
        "type": "crop_indicator",
        "match_priority": "medium",
        "description": (
            "Жёлтое поле подсолнуха — индикатор чернозёмной полосы "
            "и юга."
        ),
    },
    {
        "label": "flax field",
        "label_ru": "Поле льна",
        "type": "crop_indicator",
        "match_priority": "medium",
        "description": (
            "Голубое поле льна-долгунца — нечернозёмная полоса, север."
        ),
    },
    {
        "label": "rye field",
        "label_ru": "Поле ржи",
        "type": "crop_indicator",
        "match_priority": "low",
        "description": (
            "Ржаное поле — типичная культура северной и средней полосы."
        ),
    },
    # Tier 3 (ТЗ 5.1): стили дорожных знаков → зона страна/регион.
    {
        "label": "blue road direction sign",
        "label_ru": "Синий указатель с кириллицей",
        "type": "signage",
        "match_priority": "high",
        "description": (
            "Синий указательный знак ГОСТ Р 52290: Россия, Беларусь, Казахстан."
        ),
    },
    {
        "label": "latin script road sign",
        "label_ru": "Знак с латиницей",
        "type": "signage",
        "match_priority": "high",
        "description": (
            "Указатель венской конвенции с латиницей: страны ЕС."
        ),
    },
    {
        "label": "green ussr road sign",
        "label_ru": "Зелёный указатель советского образца",
        "type": "signage",
        "match_priority": "medium",
        "description": (
            "Зелёные советские указатели живут по всему постсоветскому пространству."
        ),
    },
    {
        "label": "reflective cataphote post",
        "label_ru": "Столбик с катафотами",
        "type": "signage",
        "match_priority": "low",
        "description": (
            "Дорожный столб со световозвращателями КД — стандарт дорог РФ/СНГ."
        ),
    },
    # Tier 3 (ТЗ 5.2): признаки инфраструктуры → культурные пояса.
    {
        "label": "concrete power line pole",
        "label_ru": "Железобетонная опора ЛЭП",
        "type": "infrastructure",
        "match_priority": "medium",
        "description": (
            "Типовая бетонная опора СВ-95/105 — распределительные сети СНГ."
        ),
    },
    {
        "label": "wooden utility pole with braces",
        "label_ru": "Деревянная опора с подкосами",
        "type": "infrastructure",
        "match_priority": "medium",
        "description": (
            "Деревянная опора с деревянными подкосами — сельская сеть средней полосы."
        ),
    },
    {
        "label": "stone culvert head",
        "label_ru": "Бутовый оголовок трубы",
        "type": "infrastructure",
        "match_priority": "medium",
        "description": (
            "Оголовок водопропускной трубы из бутового камня — дороги юга и Урала."
        ),
    },
    {
        "label": "wattle fence",
        "label_ru": "Плетень",
        "type": "infrastructure",
        "match_priority": "medium",
        "description": (
            "Плетёный забор — традиционный пояс запада Нечерноземья и Беларуси."
        ),
    },
    {
        "label": "wicket fence",
        "label_ru": "Забор-штакетник",
        "type": "infrastructure",
        "match_priority": "low",
        "description": (
            "Штакетниковый забор — юг ЕТР и запад Украины."
        ),
    },
    {
        "label": "concrete well rings",
        "label_ru": "Бетонные колодезные кольца",
        "type": "infrastructure",
        "match_priority": "low",
        "description": (
            "Кольца ЖБИ у колодца — типовая средняя полоса."
        ),
    },
    # Tier 3 (ТЗ 5.3): агропейзаж → зона.
    {
        "label": "circular irrigation field",
        "label_ru": "Круг орошения",
        "type": "agro_pattern",
        "match_priority": "high",
        "description": (
            "Круговое дождевание с поворотной осью — юг России и степные регионы."
        ),
    },
    {
        "label": "field shelterbelt strips",
        "label_ru": "Полезащитная лесополоса",
        "type": "agro_pattern",
        "match_priority": "medium",
        "description": (
            "Линейная лесополоса между полями — степная и лесостепная зона."
        ),
    },
    {
        "label": "narrow strip fields",
        "label_ru": "Узкополосные поля",
        "type": "agro_pattern",
        "match_priority": "low",
        "description": (
            "Узкие полосы старого межевания — Нечерноземье."
        ),
    },
    {
        "label": "flooded rice paddy",
        "label_ru": "Затопленный рисовый чек",
        "type": "agro_pattern",
        "match_priority": "high",
        "description": (
            "Чековая рисовая система — Краснодарский край и Дальний Восток."
        ),
    },
    # Tier 3 (ТЗ 5.4): храмы → point-зона с датировкой.
    {
        "label": "old tent-roof church",
        "label_ru": "Старая шатровая церковь",
        "type": "church",
        "match_priority": "high",
        "description": (
            "Шатровый храм XVI–XVII веков: дерево, постав, восьмегранный шатёр."
        ),
    },
    {
        "label": "orthodox church with five domes",
        "label_ru": "Пятиглавый храм",
        "type": "church",
        "match_priority": "medium",
        "description": (
            "Пять глав — традиционный силуэт с XVII века."
        ),
    },
    {
        "label": "church with columns",
        "label_ru": "Церковь с колоннами",
        "type": "church",
        "match_priority": "high",
        "description": (
            "Классицистический портик с колоннами — 1760–1840-е."
        ),
    },
    {
        "label": "red brick church",
        "label_ru": "Красная кирпичная церковь",
        "type": "church",
        "match_priority": "medium",
        "description": (
            "Кирпичная эклектика 1880–1917: красный кирпич, псевдорусский стиль."
        ),
    },
    {
        "label": "gilded orthodox domes",
        "label_ru": "Золочёные купола",
        "type": "church",
        "match_priority": "medium",
        "description": (
            "Золотые главы — современная реставрация после 1990 года."
        ),
    },
    {
        "label": "ruined church without roof",
        "label_ru": "Разрушенная церковь",
        "type": "church",
        "match_priority": "high",
        "description": (
            "Храм без куполов и кровли: закрыт/разрушен в 1930–1960-е."
        ),
    },
    # Tier 3 (ТЗ 5.5): одежда → температурная зона × сезон.
    {
        "label": "person in winter coat",
        "label_ru": "Человек в тёплой одежде",
        "type": "clothing",
        "match_priority": "medium",
        "description": (
            "Пальто, куртка, шапка: температура ниже нуля."
        ),
    },
    {
        "label": "person in light jacket",
        "label_ru": "Человек в лёгкой куртке",
        "type": "clothing",
        "match_priority": "low",
        "description": (
            "Лёгкая куртка, длинные рукава: 5–15 °C."
        ),
    },
    {
        "label": "person in short sleeves",
        "label_ru": "Человек в коротком рукаве",
        "type": "clothing",
        "match_priority": "medium",
        "description": (
            "Футболка/рубашка с коротким рукавом: выше 20 °C."
        ),
    },
    {
        "label": "person in rubber boots",
        "label_ru": "Человек в резиновых сапогах",
        "type": "clothing",
        "match_priority": "low",
        "description": (
            "Резиновые сапоги: слякоть, распутица, весна/осень."
        ),
    },
    {
        "label": "woman in floral headscarf",
        "label_ru": "Женщина в цветном платке",
        "type": "clothing",
        "match_priority": "low",
        "description": (
            "Пуховый/павловопосадский платок — пояс центра ЕТР."
        ),
    },
    # Раздел 6 (ТЗ 6.1–6.9): доп. каналы по тестовым кадрам.
    {
        "label": "stacked logging piles of lumber",
        "label_ru": "Штабеля брёвен/пиломатериалов",
        "type": "logging",
        "match_priority": "high",
        "description": (
            "Уложенные штабеля пиломатериалов у дороги — лесозаготовка рядом."
        ),
    },
    {
        "label": "fresh tree stumps clearing",
        "label_ru": "Свежая раскорчёвка с пнями",
        "type": "logging",
        "match_priority": "high",
        "description": (
            "Свежие пни и поруб — активные рубки в лесной зоне."
        ),
    },
    {
        "label": "red sandy soil in road cutting",
        "label_ru": "Рыжий песчаный грунт в каре дороги",
        "type": "soil",
        "match_priority": "medium",
        "description": (
            "Рыжий песок обочины/кара — полесско-верхневолжские пески."
        ),
    },
    {
        "label": "dark barn or farm building by road",
        "label_ru": "Тёмный амбар/сарай у дороги",
        "type": "farm",
        "match_priority": "medium",
        "description": (
            "Хозяйственная постройка — сельский профиль местности."
        ),
    },
    {
        "label": "stone-wooden manor with wooden second floor",
        "label_ru": "Каменно-деревянная усадьба",
        "type": "estate",
        "match_priority": "high",
        "description": (
            "Кирпичный первый этаж, деревянный второй с балконом и резьбой — конец XIX — начало XX века."
        ),
    },
    {
        "label": "abandoned manor house with trees in roof",
        "label_ru": "Заброшенная усадьба с деревьями в кровле",
        "type": "estate",
        "match_priority": "high",
        "description": (
            "Усадьба в запустении: деревья в кровле, доски на окнах."
        ),
    },
    {
        "label": "old linden trees near building",
        "label_ru": "Старые липы у постройки",
        "type": "park",
        "match_priority": "medium",
        "description": (
            "Липовая аллея у здания — культурная посадка старинного парка."
        ),
    },
    {
        "label": "garden flowers near wall",
        "label_ru": "Садовые цветы у стены",
        "type": "park",
        "match_priority": "medium",
        "description": (
            "Хосты и другие интродуценты у стены — марка человека, не природы."
        ),
    },
    {
        "label": "frost on green grass with bare trees",
        "label_ru": "Иней по зелёной траве при голых деревьях",
        "type": "pheno_frame",
        "match_priority": "high",
        "description": (
            "Утренник на зелёной траве и голые лиственные — поздний апрель — начало мая."
        ),
    },
    {
        "label": "spruce saplings among birches",
        "label_ru": "Еловой подрост среди берёз",
        "type": "forest",
        "match_priority": "medium",
        "description": (
            "Молодой ельник в березняке — смешанный мелколиственно-хвойный лес."
        ),
    },
    {
        "label": "pine forest edge",
        "label_ru": "Кромка соснового бора",
        "type": "forest",
        "match_priority": "low",
        "description": (
            "Сосна по краю поляны — песчаные террасы, бор."
        ),
    },
    {
        "label": "old oak trees",
        "label_ru": "Старые дубы",
        "type": "forest",
        "match_priority": "medium",
        "description": (
            "Мощные дубы у дороги — дубрава лесостепной зоны."
        ),
    },
)


PROMPT_LABELS: tuple[str, ...] = tuple(
    item["label"] for item in CLUE_DICTIONARY
)

# Grounding DINO ожидает фразы, разделённые точками.
PROMPT_TEXT = " . ".join(PROMPT_LABELS) + " ."

BY_LABEL = {
    item["label"]: item
    for item in CLUE_DICTIONARY
}

PRIORITY_ORDER = {
    "high": 0,
    "medium": 1,
    "low": 2,
}

STRONG_TYPES = {
    "building_ruin",
    "natural_landmark",
    "industrial",
    "bridge",
    "settlement_trace",
}


_ARTICLES = {"a", "an", "the"}
_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize_label(value: str) -> str:
    """Привести подпись модели к виду словаря."""

    text = str(value or "").lower().strip()
    text = text.replace("_", " ")
    text = _NON_WORD.sub(" ", text)
    words = [
        word
        for word in text.split()
        if word not in _ARTICLES
    ]

    return " ".join(words)


def canonical_label(value: str) -> str | None:
    """Найти ближайшую улику словаря.

    Grounding DINO иногда возвращает фразу с лишними словами или
    обрезанный хвост. Точное совпадение — лучший случай; иначе
    выбирается словарная фраза с максимальным пересечением слов.
    Неуверенные совпадения отбрасываются, чтобы не выдавать шум
    за географическую улику.
    """

    normalized = normalize_label(value)

    if not normalized:
        return None

    if normalized in BY_LABEL:
        return normalized

    words = set(normalized.split())
    best_label = None
    best_score = 0.0

    for label in PROMPT_LABELS:
        label_words = set(label.split())
        overlap = len(words & label_words)

        if not overlap:
            continue

        # Доля слов словаря, найденных в ответе модели. Этого
        # достаточно, чтобы принять «wooden balcony with columns»
        # и отбросить «wooden fence».
        score = overlap / len(label_words)

        if score > best_score:
            best_score = score
            best_label = label

    if best_score >= 0.6:
        return best_label

    return None


def label_ru(label: str) -> str:
    item = BY_LABEL.get(label)
    return item["label_ru"] if item else label


def clue_type(label: str) -> str:
    item = BY_LABEL.get(label)
    return item["type"] if item else "other"


def base_priority(label: str) -> str:
    item = BY_LABEL.get(label)
    return item["match_priority"] if item else "low"


def base_description(label: str) -> str:
    item = BY_LABEL.get(label)
    return item["description"] if item else ""


def is_strong_type(label: str) -> bool:
    return clue_type(label) in STRONG_TYPES


def priority_rank(value: str) -> int:
    return PRIORITY_ORDER.get(value, len(PRIORITY_ORDER))
