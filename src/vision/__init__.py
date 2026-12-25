"""Local-first, consent-gated multimodal perception package."""

from .models import MultimodalObservation, OcrResult, VisionConsentPolicy
from .ocr import inspect_image_metadata, run_local_ocr
from .perception import MultimodalPerceiver
from .provider import OpenAICompatVisionAdapter, VisionModelAdapter, model_supports_vision
from .tools import register_vision_tools

__all__ = [
    "MultimodalObservation",
    "MultimodalPerceiver",
    "OcrResult",
    "OpenAICompatVisionAdapter",
    "VisionConsentPolicy",
    "VisionModelAdapter",
    "inspect_image_metadata",
    "model_supports_vision",
    "register_vision_tools",
    "run_local_ocr",
]
