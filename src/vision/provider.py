"""Capability detection and consent-gated multimodal cloud vision adapter."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Protocol

from src.brain.http_utils import post_json
from src.brain.models import ProviderError
from src.mcp.security import wrap_untrusted_output

_VISION_MODEL_MARKERS = (
    "-vl",
    "vision",
    "gpt-4o",
    "gpt-4.1",
    "gemini",
    "claude-3",
    "claude-sonnet-4",
    "claude-opus-4",
    "pixtral",
    "llama-3.2-11b-vision",
    "llama-3.2-90b-vision",
)


def model_supports_vision(model_name: str) -> bool:
    """Honest capability check — never pretend a text-only model sees images."""
    low = (model_name or "").strip().lower()
    if not low or low == "mock-deterministic-v1":
        return False
    return any(marker in low for marker in _VISION_MODEL_MARKERS)


class VisionModelAdapter(Protocol):
    model: str

    def describe_image(self, image_path: Path, prompt: str) -> tuple[bool, str, str | None]:
        ...


class OpenAICompatVisionAdapter:
    """Sends a single explicitly consented image to an OpenAI-compatible VL endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = max(5.0, float(timeout))

    def describe_image(self, image_path: Path, prompt: str) -> tuple[bool, str, str | None]:
        if not model_supports_vision(self.model):
            return False, "", f"Configured model '{self.model}' is text-only and cannot process images."
        if not self.api_key:
            return False, "", "No API key configured for cloud vision."
        mime, _ = mimetypes.guess_type(str(image_path))
        if not mime or not mime.startswith("image/"):
            mime = "image/png"
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        endpoint = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )
        payload = {
            "model": self.model,
            "max_tokens": 500,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }
            ],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            resp = post_json(endpoint, payload, headers=headers, timeout=self.timeout)
        except ProviderError as exc:
            return False, "", f"Cloud vision error: {exc}"
        except Exception as exc:
            return False, "", f"Cloud vision failed: {exc}"
        choices = resp.get("choices") or []
        if not choices:
            return False, "", "Cloud vision returned no choices."
        text = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
        framed, _ = wrap_untrusted_output("cloud_vision", self.model, text, max_bytes=8000)
        return True, framed, None
