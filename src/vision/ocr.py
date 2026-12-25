"""Offline local OCR via installed `tesseract` CLI + PIL image metadata."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from src.mcp.security import wrap_untrusted_output

from .models import OcrResult

_MAX_IMAGE_BYTES = 25 * 1024 * 1024
_MAX_OCR_CHARS = 8000


def inspect_image_metadata(path: Path) -> tuple[int, int, str]:
    """Read image dimensions and format without uploading anywhere."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            return int(img.width), int(img.height), str(img.format or "").upper()
    except Exception:
        return 0, 0, path.suffix.lstrip(".").upper()


def run_local_ocr(
    image_path: str | Path,
    *,
    lang: str = "eng",
    timeout: float = 20.0,
) -> OcrResult:
    """Run offline Tesseract OCR on `image_path` (strictly local, untrusted-framed)."""
    path = Path(image_path).expanduser().resolve()
    if not path.is_file():
        return OcrResult(ok=False, error=f"Image file not found: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        return OcrResult(ok=False, error=str(exc))
    if size > _MAX_IMAGE_BYTES:
        return OcrResult(ok=False, error=f"Image exceeds max size of {_MAX_IMAGE_BYTES // (1024*1024)} MiB.")

    width, height, fmt = inspect_image_metadata(path)
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return OcrResult(
            ok=False,
            width=width,
            height=height,
            image_format=fmt,
            error="tesseract is not installed for local OCR.",
        )

    try:
        proc = subprocess.run(
            [tesseract, str(path), "stdout", "-l", lang],
            capture_output=True,
            text=True,
            timeout=max(2.0, float(timeout)),
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return OcrResult(ok=False, width=width, height=height, image_format=fmt, error=f"OCR failed: {exc}")

    if proc.returncode != 0:
        return OcrResult(
            ok=False,
            width=width,
            height=height,
            image_format=fmt,
            error=f"tesseract exit {proc.returncode}: {(proc.stderr or '').strip()[:240]}",
        )

    raw_text = (proc.stdout or "").strip()
    truncated = len(raw_text) > _MAX_OCR_CHARS
    clipped = raw_text[:_MAX_OCR_CHARS]
    framed, frame_trunc = wrap_untrusted_output("local_ocr", path.name, clipped, max_bytes=16_000)
    return OcrResult(
        ok=True,
        text=framed,
        engine="tesseract",
        width=width,
        height=height,
        image_format=fmt,
        truncated=bool(truncated or frame_trunc),
    )
