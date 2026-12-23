"""Wake-word interfaces, push-to-talk fallback, and optional openWakeWord adapter."""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from typing import Protocol, runtime_checkable

from .models import VoiceDependencyError, VoiceModelError


@runtime_checkable
class WakeWordEngine(Protocol):
    """Detects wake activation from PCM audio frames or manual trigger."""

    wake_phrase: str

    def detect_frame(self, pcm_frame: bytes) -> bool: ...
    def reset(self) -> None: ...


class PushToTalkTrigger:
    """Zero-CPU manual push-to-talk activation fallback."""

    def __init__(self, wake_phrase: str = "jarvis") -> None:
        self.wake_phrase = wake_phrase
        self._armed = False

    def trigger(self) -> None:
        self._armed = True

    def detect_frame(self, _pcm_frame: bytes) -> bool:
        if self._armed:
            self._armed = False
            return True
        return False

    def reset(self) -> None:
        self._armed = False


class TranscriptWakeWord:
    """Helper that checks whether a transcript begins with the configured wake phrase."""

    def __init__(self, wake_phrase: str = "jarvis") -> None:
        self.wake_phrase = wake_phrase.strip().lower()
        escaped = re.escape(self.wake_phrase)
        self._pattern = re.compile(
            rf"^\s*(?:hey\s+|ok\s+|okay\s+)?{escaped}\b[\s,.:;!?-]*",
            re.IGNORECASE,
        )

    def match_and_strip(self, text: str) -> tuple[bool, str]:
        """Return `(matched, remainder_text)` after stripping leading wake phrase."""
        if not self.wake_phrase:
            return True, text.strip()
        match = self._pattern.match(text)
        if not match:
            return False, text.strip()
        return True, text[match.end():].strip()

    def detect_frame(self, _pcm_frame: bytes) -> bool:
        return False

    def reset(self) -> None:
        pass


class OpenWakeWordAdapter:
    """Optional local openWakeWord adapter (lazy import; never auto-downloads)."""

    def __init__(
        self,
        *,
        wake_phrase: str = "hey jarvis",
        model_path: str | Path = "",
        melspec_model_path: str | Path = "",
        embedding_model_path: str | Path = "",
        threshold: float = 0.5,
    ) -> None:
        self.wake_phrase = wake_phrase
        self.model_path = Path(model_path) if model_path else None
        self.melspec_model_path = Path(melspec_model_path) if melspec_model_path else None
        self.embedding_model_path = Path(embedding_model_path) if embedding_model_path else None
        self.threshold = threshold
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            from openwakeword.model import Model  # type: ignore[import-not-found]
        except ImportError as exc:
            raise VoiceDependencyError(
                "openWakeWord is not installed. Use push-to-talk (JARVIS_WAKE_ENGINE=ptt) "
                "or install openwakeword inside ~/Documents/J.A.R.V.I.S/tools/voice/."
            ) from exc

        if self.model_path is None or not self.model_path.exists():
            raise VoiceModelError(
                f"Wake-word model not found at '{self.model_path or '<unset>'}'. "
                "Download hey_jarvis_v0.1.onnx into ~/Documents/J.A.R.V.I.S/models/openwakeword/."
            )

        sig = inspect.signature(Model.__init__)
        params = sig.parameters
        kwargs: dict[str, object] = {}
        if "wakeword_model_paths" in params:
            # openWakeWord 0.4.x API
            kwargs["wakeword_model_paths"] = [str(self.model_path)]
            if self.melspec_model_path and self.melspec_model_path.exists():
                kwargs["melspec_onnx_model_path"] = str(self.melspec_model_path)
            if self.embedding_model_path and self.embedding_model_path.exists():
                kwargs["embedding_onnx_model_path"] = str(self.embedding_model_path)
        else:
            # openWakeWord 0.6.x+ API
            kwargs["wakeword_models"] = [str(self.model_path)]
            if "inference_framework" in params:
                kwargs["inference_framework"] = "onnx"
            if self.melspec_model_path and self.melspec_model_path.exists():
                kwargs["melspec_model_path"] = str(self.melspec_model_path)
            if self.embedding_model_path and self.embedding_model_path.exists():
                kwargs["embedding_model_path"] = str(self.embedding_model_path)
        self._model = Model(**kwargs)

    def detect_frame(self, pcm_frame: bytes) -> bool:
        self._ensure_loaded()
        import numpy as np  # type: ignore[import-not-found]

        sample_count = len(pcm_frame) // 2
        if sample_count == 0:
            return False
        audio = np.frombuffer(pcm_frame[: sample_count * 2], dtype=np.int16)
        scores = self._model.predict(audio)
        return any(float(score) >= self.threshold for score in scores.values())

    def score_frame(self, pcm_frame: bytes) -> float:
        """Return max wake-word score (0.0..1.0) for diagnostics and testing."""
        self._ensure_loaded()
        import numpy as np  # type: ignore[import-not-found]

        sample_count = len(pcm_frame) // 2
        if sample_count == 0:
            return 0.0
        audio = np.frombuffer(pcm_frame[: sample_count * 2], dtype=np.int16)
        scores = self._model.predict(audio)
        return max((float(v) for v in scores.values()), default=0.0)

    def reset(self) -> None:
        if self._model is not None and hasattr(self._model, "reset"):
            self._model.reset()
