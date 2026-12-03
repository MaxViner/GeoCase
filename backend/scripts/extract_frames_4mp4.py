"""Извлечение ключевых кадров 4.mp4 в проектную папку (ASCII-путь)."""

import cv2
from pathlib import Path

VIDEO = Path(
    r"D:\teamwok\video-service\backend\data"
    r"\7f32c8426951421a8a23ae7fa65b3036"
    r"\runs\0c34ee4f1bcd4f519bec5771867d710a\preview.mp4"
)
OUT = Path(r"D:\teamwok\video-service\backend\data\_frames4")

# Ключевые таймкоды: начало, ошибки отчёта, критические объекты.
KEY = [
    1.3, 2.0, 4.0, 14.7, 20.0, 30.0, 42.7, 44.7, 47.3, 48.0,
    60.0, 71.3, 74.7, 81.3, 84.0, 90.0, 92.7, 107.3, 111.3, 114.7,
    120.0, 121.3, 138.0, 146.7, 147.3, 160.0, 168.0, 175.3,
    181.3, 188.7, 194.7, 200.0, 209.3, 220.0, 227.3, 240.0,
    248.0, 248.7, 257.3, 260.0, 268.7, 280.0, 296.7, 301.3,
    308.7, 310.0, 320.0, 330.0,
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(VIDEO))

    if not cap.isOpened():
        raise SystemExit(f"cannot open {VIDEO}")

    for seconds in KEY:
        cap.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000.0)
        ok, frame = cap.read()

        if not ok or frame is None:
            print("miss", seconds)
            continue

        name = OUT / f"t{seconds:07.2f}.jpg"
        cv2.imwrite(str(name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        print(name.name, frame.shape)

    cap.release()


if __name__ == "__main__":
    main()
