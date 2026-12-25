"""Data models and privacy/consent policy for multimodal perception."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class VisionConsentPolicy:
    """Enforces local-first privacy for image/screen perception."""

    cloud_vision_allowed: bool = False
    allow_screen_capture_on_request: bool = True
    auto_cleanup_temp_captures: bool = True

    def can_upload_to_cloud(self, *, explicit_user_consent: bool = False) -> bool:
        return bool(self.cloud_vision_allowed or explicit_user_consent)


@dataclass(frozen=True)
class OcrResult:
    ok: bool
    text: str = ""
    engine: str = "tesseract"
    width: int = 0
    height: int = 0
    image_format: str = ""
    error: str | None = None
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "text": self.text,
            "engine": self.engine,
            "width": self.width,
            "height": self.height,
            "image_format": self.image_format,
            "error": self.error,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class MultimodalObservation:
    ok: bool
    source: str  # "image_file" | "screen" | "window"
    ocr_text: str = ""
    cloud_description: str = ""
    cloud_used: bool = False
    vision_model: str = ""
    active_window: dict[str, Any] = field(default_factory=dict)
    accessibility_summary: str = ""
    browser_dom_hint: str = ""
    width: int = 0
    height: int = 0
    error: str | None = None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "source": self.source,
            "ocr_text": self.ocr_text,
            "cloud_description": self.cloud_description,
            "cloud_used": self.cloud_used,
            "vision_model": self.vision_model,
            "active_window": dict(self.active_window),
            "accessibility_summary": self.accessibility_summary,
            "browser_dom_hint": self.browser_dom_hint,
            "width": self.width,
            "height": self.height,
            "error": self.error,
            "notes": list(self.notes),
        }
