"""Собирает иконку лаунчера из логотипа фронтенда.

Берёт frontend/public/LOGO.jpg, вырезает центральный квадрат
(чтобы иконка не была сплющена) и сохраняет многоразмерный
geocase.ico рядом с этим скриптом.

Запуск:  backend/.venv/Scripts/python.exe launcher/make_icon.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

LAUNCHER_DIR = Path(__file__).resolve().parent
ROOT_DIR = LAUNCHER_DIR.parent
SOURCE = ROOT_DIR / "frontend" / "public" / "LOGO.jpg"
TARGET = LAUNCHER_DIR / "geocase.ico"

# Размеры, которые Windows показывает в проводнике, панели задач,
# меню «Пуск» и на вкладке свойств ярлыка.
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> None:
    if not SOURCE.exists():
        raise SystemExit(f"Нет файла логотипа: {SOURCE}")

    image = Image.open(SOURCE).convert("RGB")

    # Центральный квадрат — так логотип не искажается при
    # приведении к квадратной иконке.
    side = min(image.size)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    square = image.crop((left, top, left + side, top + side))

    square.save(TARGET, format="ICO", sizes=[(s, s) for s in ICON_SIZES])

    # PNG-версия пригодится для превью в README и как запасной
    # вариант, если ICO не понравится.
    square.resize((256, 256), Image.LANCZOS).save(
        LAUNCHER_DIR / "geocase.png", format="PNG"
    )

    print(f"Готово: {TARGET}")
    print(f"Размеры: {', '.join(str(s) for s in ICON_SIZES)}")


if __name__ == "__main__":
    main()
