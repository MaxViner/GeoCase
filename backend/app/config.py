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
    "ocr": 9.0,
    "structure": 3.0,
    "visual_analysis": 22.0,
    "place_profile": 18.0,
    "location_evidence": 8.0,
    "summary": 4.0,
    "video_structure": 3.0,
    "location_prompt": 10.0,
}