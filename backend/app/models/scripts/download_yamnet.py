"""Скачать YAMNet ONNX в app/models/yamnet.onnx."""

from pathlib import Path

from huggingface_hub import hf_hub_download

REPO_ID = "rostrumstudios/yamnet"
FILENAME = "yamnet.onnx"
TARGET = Path("app/models/yamnet.onnx")


def main() -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)

    print(f"Downloading {REPO_ID}/{FILENAME} ...")

    path = hf_hub_download(
        repo_id=REPO_ID,
        filename=FILENAME,
        local_dir=TARGET.parent,
    )

    downloaded = Path(path)

    if downloaded.name != TARGET.name:
        downloaded.replace(TARGET)

    print(f"Saved: {TARGET.resolve()}")
    print(f"Size: {TARGET.stat().st_size} bytes")


if __name__ == "__main__":
    main()