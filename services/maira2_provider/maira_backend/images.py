"""Resolve image IDs strictly inside the configured image directory."""
from pathlib import Path

from PIL import Image


def load_image(image_dir: Path, image_id: str):
    if not image_id or Path(image_id).name != image_id or image_id.startswith("."):
        raise ValueError("image_id must be a plain image filename")
    root = image_dir.resolve()
    path = (root / image_id).resolve()
    if not path.is_relative_to(root):
        raise ValueError("image_id escapes the configured image directory")
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        raise ValueError("Only PNG and JPEG images are supported")
    if not path.is_file():
        raise FileNotFoundError("Unknown image_id")
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("Image exceeds 20 MiB")
    with Image.open(path) as source:
        if source.format not in {"PNG", "JPEG"}:
            raise ValueError("Image content is not PNG or JPEG")
        if source.width * source.height > 25_000_000:
            raise ValueError("Image exceeds 25 million pixels")
        return source.convert("RGB")
