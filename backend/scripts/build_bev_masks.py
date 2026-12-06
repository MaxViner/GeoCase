"""Генерация пиксельных масок SegFormer по существующим кадрам.

Запуск из backend:
    .venv/Scripts/python.exe scripts/build_bev_masks.py --job 7f32c8426951421a8a23ae7fa65b3036

Читает frames из stages.visual_analysis.result, открывает jpg-артефакты,
прогоняет SegFormer, сохраняет маски в runs/<run>/masks/.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT))

from PIL import Image
import numpy as np

from app.services.geoMatchService.masks import save_mask, MASK_LABELS


SCENE_MODEL = "nvidia/segformer-b0-finetuned-ade-512-512"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args()

    folder = ROOT / "data" / args.job
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    frames = ((job.get("stages") or {}).get("visual_analysis") or {}).get("result") or {}
    frames = frames.get("frames") or []

    if not frames:
        print("Нет кадров visual_analysis.result.frames")
        return 1

    print(f"Кадры: {len(frames)}")

    # Загружаем модель один раз
    print("Загружаю SegFormer...")
    import torch
    from transformers import AutoImageProcessor, SegformerForSemanticSegmentation

    processor = AutoImageProcessor.from_pretrained(SCENE_MODEL)
    model = SegformerForSemanticSegmentation.from_pretrained(SCENE_MODEL).eval()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = model.to(device)
    print(f"  device={device}")

    total = 0
    saved = 0
    errors = 0

    try:
        for frame in frames:
            artifact = frame.get("artifact", "")
            if not artifact:
                continue

            ts = frame.get("timestamp", "?")
            path = folder / artifact

            if not path.is_file():
                errors += 1
                continue

            try:
                with Image.open(path) as source:
                    image = source.convert("RGB")

                inputs = processor(images=image, return_tensors="pt").to(device)

                with torch.inference_mode():
                    outputs = model(**inputs)

                probabilities = torch.nn.functional.softmax(outputs.logits, dim=1)[0]
                segmentation = probabilities.argmax(dim=0).cpu().numpy()
            except Exception as e:
                errors += 1
                continue

            # Пишем маски рядом с артефактом кадра, в его же run-папке
            frame_dir = path.parent
            mask_dir = frame_dir / "masks"
            mask_dir.mkdir(parents=True, exist_ok=True)

            stem = Path(str(artifact)).stem
            masks_for_frame = 0

            for label_id in np.unique(segmentation):
                label = str(model.config.id2label.get(int(label_id), ""))
                kind = MASK_LABELS.get(label)
                if not kind:
                    continue

                mask = (segmentation == int(label_id)).astype(np.uint8)
                if int(mask.sum()) < 64:
                    continue

                try:
                    save_mask(mask_dir, stem, kind, mask)
                    masks_for_frame += 1
                except Exception:
                    continue

            if masks_for_frame:
                saved += 1
            total += 1

            if total % 10 == 0:
                print(f"  {total}/{len(frames)} frames, {saved} with masks")

    finally:
        del model, processor
        import gc
        gc.collect()

    print(f"Готово: {total} кадров обработано, {saved} с масками, {errors} ошибок")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
