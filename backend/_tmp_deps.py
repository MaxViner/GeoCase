import importlib.util
import shutil
import sys

mods = [
    "torch",
    "transformers",
    "sahi",
    "cv2",
    "timm",
    "segment_anything",
    "ultralytics",
    "easyocr",
    "scenedetect",
    "PIL",
    "numpy",
]

print("python:", sys.version.split()[0])

for name in mods:
    try:
        found = importlib.util.find_spec(name) is not None
    except Exception as exc:  # noqa: BLE001
        found = f"error: {exc}"
    print(f"{name}: {found}")

print("ffmpeg:", shutil.which("ffmpeg"))
print("ffprobe:", shutil.which("ffprobe"))
