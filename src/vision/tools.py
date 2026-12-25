"""Multimodal perception tools registered into ToolRegistry."""

from __future__ import annotations

from typing import Any

from src.brain.models import ToolSpec
from src.runtime.tools import ToolExecutionResult, ToolRegistry

from .ocr import run_local_ocr
from .perception import MultimodalPerceiver


def register_vision_tools(registry: ToolRegistry, perceiver: MultimodalPerceiver) -> None:
    """Expose local-first OCR, explicit screen+AT-SPI observation, and consent-gated VL."""

    def _ocr(args: dict[str, Any]) -> ToolExecutionResult:
        res = run_local_ocr(str(args["path"]), lang=str(args.get("lang") or "eng"))
        return ToolExecutionResult(ok=res.ok, tool="vision_ocr_image", data=res.to_dict(), error=res.error)

    def _describe(args: dict[str, Any]) -> ToolExecutionResult:
        obs = perceiver.observe_image_file(
            str(args["path"]),
            prompt=str(args.get("prompt") or "Describe this image clearly and report any visible errors or UI elements."),
            use_cloud=bool(args.get("use_cloud", False)),
            explicit_user_consent=bool(args.get("explicit_user_consent", False)),
        )
        return ToolExecutionResult(ok=obs.ok, tool="vision_describe_image", data=obs.to_dict(), error=obs.error)

    def _screen(args: dict[str, Any]) -> ToolExecutionResult:
        obs = perceiver.observe_screen(
            window=args.get("window") or None,
            include_accessibility=bool(args.get("include_accessibility", True)),
            use_cloud=bool(args.get("use_cloud", False)),
            explicit_user_consent=bool(args.get("explicit_user_consent", False)),
            prompt=str(args.get("prompt") or "Explain what is visible on this screen, especially any errors or dialogs."),
        )
        return ToolExecutionResult(ok=obs.ok, tool="vision_observe_screen", data=obs.to_dict(), error=obs.error)

    registry.register(ToolSpec(name="vision_ocr_image", description="Run offline local Tesseract OCR on a user-provided image file (never uploads to cloud; output is untrusted data).", parameters={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}, "lang": {"type": "string"}}}, category="observe"), _ocr, is_action=False)
    registry.register(ToolSpec(name="vision_describe_image", description="Inspect a user-provided screenshot or image locally with OCR, and optionally a consent-gated cloud vision model when explicitly permitted.", parameters={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}, "prompt": {"type": "string"}, "use_cloud": {"type": "boolean"}, "explicit_user_consent": {"type": "boolean"}}}, category="observe"), _describe, is_action=False)
    registry.register(ToolSpec(name="vision_observe_screen", description="On explicit user request only, capture the current screen or a specific window and combine local OCR with Hypruse AT-SPI accessibility info. Never uploads to cloud without consent.", parameters={"type": "object", "properties": {"window": {"type": "string"}, "include_accessibility": {"type": "boolean"}, "use_cloud": {"type": "boolean"}, "explicit_user_consent": {"type": "boolean"}, "prompt": {"type": "string"}}}, category="observe"), _screen, is_action=False)
