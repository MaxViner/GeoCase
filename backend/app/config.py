"""Общие настройки сервиса.

Здесь собраны простые константы: лимиты длительности и разрешения
видео, параметры превью, языки OCR, веса этапов для полосы
прогресса и раскладка файлов задания.

Менять эти значения можно без правки логики этапов.
"""

from pathlib import Path

# ─────────────────────────── модели ──────────────────────────

# Корень пакета app и папка с ONNX-моделями (YOLOv8n и другие).
APP_DIR = Path(__file__).resolve().parent
MODELS_DIR = APP_DIR / "models"

# ─────────────────────────── видео ───────────────────────────

# Верхняя граница длительности. Длинные ролики обрабатываются
# дольше, но именно для них важно много кадров (500+).
MAX_DURATION_SECONDS = 60 * 60
MAX_SOURCE_PIXELS = 4096 * 2160

PREVIEW_WIDTH = 1280
PREVIEW_CRF = 24
PREVIEW_PRESET = "veryfast"

DEFAULT_ANALYSIS_FRAMES = 500
MAX_ANALYSIS_FRAMES = 2000
MIN_FRAME_SPACING_SECONDS = 0.35

# ─────────────────── отбор кадров (frame_selection) ───────────────────
#
# Бюджет MAX_ANALYSIS_FRAMES — потолок, а не цель: стадия сама решает,
# сколько кадров реально нужно. Скрининг идёт на низком FPS и уменьшенном
# разрешении, поэтому дешёвый; финальные кадры извлекаются в полном
# разрешении только для отобранных моментов.

FRAME_SELECTION_ENABLED = True
SCREENING_FPS = 1.5
SCREENING_RESOLUTION = 384

# Веса сигналов информативности. Калибруются на эталонных видео;
# значения — стартовая гипотеза, а не «истина».
FRAME_SELECTION_WEIGHTS = {
    "motion": 1.0,
    "sharpness": 0.6,
    "entropy": 0.4,
    "edges": 0.8,
    "scene": 0.5,
}

# Сколько лучших кадров брать из одного кластера и насколько часто
# добавлять страховочную равномерную выборку (секунды).
FRAME_SELECTION_PER_CLUSTER = 2
FRAME_SELECTION_RESCUE_INTERVAL = 30.0
FRAME_SELECTION_MIN_SCORE = 0.05

OCR_LANGUAGES = ("ru", "en")

# ─────────────────────── OCR внутри visual_analysis ───────────────────────
#
# OCR запускается не по полным кадрам, а по кропам объектов, которые
# нашёл детектор гео-улик. В таблице перечислены только классы, у
# которых ожидается читаемый текст. Машины, люди, деревья и
# знаки-символы сюда не входят.
OCR_CLASSES = {
    "kilometer post": {
        "kind": "km_post",
        "label_ru": "Километровый столб",
    },
    "settlement entrance sign": {
        "kind": "place_name",
        "label_ru": "Знак населённого пункта",
    },
    "memorial stele": {
        "kind": "sign_text",
        "label_ru": "Стела",
    },
    "information signboard": {
        "kind": "sign_text",
        "label_ru": "Вывеска или табличка",
    },
    "bus stop": {
        "kind": "transport",
        "label_ru": "Остановка",
    },
    "road sign or post": {
        "kind": "sign_text",
        "label_ru": "Дорожный знак или столб",
    },
}

OCR_MIN_CONFIDENCE = 0.5
OCR_CROP_MARGIN = 0.12
OCR_MIN_CROP_WIDTH = 40
OCR_MIN_CROP_HEIGHT = 15
OCR_TEXT_SCORE = 0.3
OCR_FULL_FRAME_WIDTH = 1280
OCR_TRACK_MAX_GAP_SECONDS = 30.0
OCR_TRACK_MAX_DISTANCE = 0.45
OCR_TRACK_MAX_AREA_RATIO = 3.0

OCR_MODEL_DIR = MODELS_DIR / "rapidocr"
OCR_REC_MODEL = OCR_MODEL_DIR / "cyrillic_PP-OCRv3_rec_infer.onnx"
OCR_REC_DICT = OCR_MODEL_DIR / "cyrillic_dict.txt"

# ─────────────────────── фильтр галлюцинаций ASR ───────────────────────
#
# Whisper на шуме и тишине любит выдавать уверенные «фантомные»
# фразы. Слишком низкая avg_logprob или высокая no_speech_prob —
# повод выбросить сегмент ещё до заведения улик.

ASR_MIN_AVG_LOGPROB = -1.0
ASR_SOFT_AVG_LOGPROB = -0.65
ASR_MAX_NO_SPEECH_PROB = 0.6
ASR_MAX_SEGMENT_SECONDS = 25.0
ASR_MIN_WORDS_LONG_SEGMENT = 3
ASR_REPEAT_WINDOW = 6
ASR_REPEAT_LIMIT = 2
ASR_UNCERTAIN_FACTOR = 0.7
ASR_HALLUCINATION_PHRASES = (
    "продолжение следует",
    "спасибо за просмотр",
    "подписывайтесь на канал",
    "субтитры сделал",
    "редактор субтитров",
)

# Непроверенный по справочнику топоним/адрес весит меньше проверенного.
UNVERIFIED_CLUE_FACTOR = 0.85

# ───────────────────── валидация топонимов Nominatim ─────────────────────
#
# Все place_mention/address перед заведением улики сверяются со
# справочником. Nominatim требует не чаще одного запроса в секунду;
# при недоступности сервиса улика остаётся, но с пониженным весом.

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_TIMEOUT = 4.0
NOMINATIM_MIN_INTERVAL = 1.1
NOMINATIM_MAX_LOOKUPS = 12
NOMINATIM_UNAVAILABLE_COOLDOWN = 120.0

# ───────────────── регион по умолчанию и OSM-сопоставление ─────────────────
#
# Раньше DEFAULT_REGION был зашит в контракте улик. Теперь это
# настройка: профиль задания (profile.region) по-прежнему имеет
# приоритет, а это значение — только запасная полоса.
DEFAULT_REGION = [56.0, 58.6]

# Радиус вокруг найденной OSM-точки километрового столба. Узкая
# полоса нужна, чтобы km_post_match действительно выделял гипотезу.
KM_POST_MATCH_RADIUS_KM = 2.5

# ─────────────────────── ботаника и исторические улики ───────────────────────

TREE_MODEL_PATH = MODELS_DIR / "tree_species.onnx"
TREE_LABELS_PATH = MODELS_DIR / "tree_species_labels.txt"

# Грубая оценка возраста дерева по диаметру ствола.
TREE_CM_PER_YEAR = 2.5

# Доля площади дерева, попавшая в контур строения: выше порога
# считаем, что дерево растёт на фундаменте/в стене.
HISTORY_TREE_OVERLAP = 0.5
HISTORY_TREE_MIN_CONFIDENCE = 0.4

# ─────────────────────── аггрегация повторов OCR ───────────────────────

# Коэффициент ослабления негативной улики внутри группы, если в той
# же группе есть и подтверждающая улика. Калибруется по прогонам.
CONFLICT_NEGATIVE_FACTOR = 0.5

# ─────────────────── привязка к карте (map_localization) ───────────────────
#
# Завершающая стадия превращает собранные улики в поля ввода для
# поиска на карте: либо точку съёмки, либо область поиска. Радиусы
# подобраны по точности геокодера: город — это десятки километров,
# деревня — единицы, улица — сотни метров.

MAP_SEARCH_ENABLED = True

# Км → половины стороны bbox вокруг точки-кандидата.
PLACE_PRECISION_RADIUS_KM = {
    "country": 120.0,
    "state": 60.0,
    "region": 45.0,
    "province": 45.0,
    "city": 14.0,
    "town": 7.0,
    "municipality": 6.0,
    "district": 5.0,
    "village": 3.0,
    "hamlet": 1.5,
    "suburb": 3.5,
    "neighbourhood": 2.0,
    "quarter": 2.0,
    "locality": 4.0,
    "farm": 1.2,
    "isolated_dwelling": 0.5,
    "retail": 0.8,
    "road": 1.0,
    "street": 0.5,
    "building": 0.2,
    "house": 0.15,
}
PLACE_RADIUS_DEFAULT_KM = 4.0

# GPS из метаданных файла: точка съёмки с технической погрешностью.
GPS_ACCURACY_KM = 0.15

# Кандидат считается «точкой», если его радиус неопределённости
# не больше этого числа км. Иначе выводится область.
POINT_AREA_MAX_SIDE_KM = 3.0

# Сколько априорных широтных полос отдаём на карту.
MAX_LATITUDE_BANDS = 6

# Итоговая область не может быть уже этого порога: меньше — только
# конкретная улика (GPS, км-столб, адрес), а не пересечение полос.
MIN_AREA_SIDE_KM = 1.0

# Сеть: стадия должна деградировать молча и честно.
MAP_SEARCH_NETWORK_TIMEOUT = 6.0
MAP_SEARCH_MAX_GEOCODING = 10
MAP_SEARCH_MAX_OVERPASS = 4
MAP_SEARCH_OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)

# Сколько км-столбов сопоставляем с OSM за один прогон.
KM_POST_MATCH_LIMIT = 3

# Допусс позиции км-столба вдоль дороги: реальная разметка км идёт от
# начала трассы, направление отсчёта неизвестно — держим оба варианта.
KM_POST_ALONG_TOLERANCE_KM = 1.5

# Веса групп улик при оценке уверенности привязки (ортогональные
# каналы не суммируются как независимые — берётся сильнейший).
MAP_SEARCH_GROUP_WEIGHTS = {
    "geo": 1.0,
    "infra": 0.85,
    "toponym": 0.7,
    "admin": 0.5,
    "season": 0.3,
    "flora": 0.3,
    "fauna": 0.25,
    "landscape": 0.2,
    "text": 0.15,
}

# ─────────────────────────── хранилище ───────────────────────
#
# Раскладка (совпадает с текущей в jobs.py, server.py, pipeline.py):
#
#   backend/data/<uuid_hex>/
#       job.json                  ← метаданные задания (пишет jobs.py)
#       original.bin              ← исходное видео (пишет server.py)
#       report.md                 ← Markdown-отчёт
#       prepared/<...>            ← артефакты этапа prepare (preview и т.п.)
#       result/coordinates.json   ← финальный результат (координаты)
#       runs/<run_id>/<...>       ← артефакты конкретного прогона
#
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

JOB_FILENAME = "job.json"
SOURCE_FILENAME = "original.bin"
REPORT_FILENAME = "report.md"

RUNS_SUBDIR = "runs"
PREPARED_SUBDIR = "prepared"
RESULT_SUBDIR = "result"
RESULT_FILENAME = "coordinates.json"

# ─────────────────────────── этапы ───────────────────────────

STAGE_WEIGHTS = {
    "prepare": 3.0,
    "metadata": 3.0,
    "scenes": 5.0,
    "speech": 9.0,
    "audio_structure": 3.0,
    "structure": 3.0,
    "frame_selection": 2.0,
    "visual_analysis": 27.0,
    "place_profile": 17.0,
    "location_evidence": 8.0,
    "summary": 4.0,
    "video_structure": 3.0,
    "location_prompt": 9.0,
    "map_localization": 4.0,
}