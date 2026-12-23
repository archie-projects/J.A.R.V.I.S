"""Text-to-speech (TTS) protocol, mock engine, local adapters, and optional ElevenLabs."""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol, runtime_checkable

from src.brain.http_utils import redact_secrets

from .models import SynthesisResult, VoiceDependencyError, VoiceError, VoiceModelError


@runtime_checkable
class TtsEngine(Protocol):
    """Synthesizes natural-language text into playable audio bytes."""

    name: str

    def synthesize(self, text: str, *, voice: str = "") -> SynthesisResult: ...


class MockTtsEngine:
    """Offline mock TTS engine recording all synthesized phrases."""

    def __init__(self, *, name: str = "mock_tts") -> None:
        self.name = name
        self.spoken: list[str] = []

    def synthesize(self, text: str, *, voice: str = "") -> SynthesisResult:
        self.spoken.append(text)
        return SynthesisResult(
            audio_bytes=text.encode("utf-8"),
            sample_rate=16000,
            audio_format="wav",
            engine=self.name,
            voice=voice or "mock",
        )


class PiperTtsAdapter:
    """Optional local Piper neural TTS CLI adapter (CPU ONNX, 0 MB VRAM)."""

    def __init__(
        self,
        *,
        binary: str = "piper",
        model_path: str | Path = "",
        timeout: float = 45.0,
    ) -> None:
        self.name = "piper"
        self.binary = binary
        self.model_path = Path(model_path) if model_path else None
        self.timeout = timeout

    def _resolve_binary(self) -> str | None:
        found = shutil.which(self.binary)
        if found:
            return found
        # Check project-local isolated voice venv automatically.
        local_candidate = Path(__file__).resolve().parents[2] / "tools" / "voice" / "bin" / "piper"
        if local_candidate.is_file():
            return str(local_candidate)
        return None

    def _sample_rate(self) -> int:
        if self.model_path is None:
            return 22050
        meta_path = Path(str(self.model_path) + ".json")
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                return int(meta.get("audio", {}).get("sample_rate", 22050))
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        return 22050

    def synthesize(self, text: str, *, voice: str = "") -> SynthesisResult:
        if not text.strip():
            return SynthesisResult(audio_bytes=b"", engine=self.name, voice=voice)
        binary_path = self._resolve_binary()
        if binary_path is None:
            raise VoiceDependencyError(
                f"Piper binary '{self.binary}' not found. Automatic installs are disabled."
            )
        if self.model_path is None or not self.model_path.is_file():
            raise VoiceModelError(
                f"Piper voice model not found at '{self.model_path or '<unset>'}'. "
                "Obtain approval before downloading voice models."
            )
        proc = subprocess.run(
            [binary_path, "--model", str(self.model_path), "--output-raw"],
            input=text.encode("utf-8"),
            capture_output=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()[:300]
            raise VoiceError(f"Piper synthesis failed (exit {proc.returncode}): {err}")
        sr = self._sample_rate()
        from .stt import pcm_to_wav_bytes

        wav_bytes = pcm_to_wav_bytes(proc.stdout, sample_rate=sr, channels=1)
        return SynthesisResult(
            audio_bytes=wav_bytes,
            sample_rate=sr,
            audio_format="wav",
            engine=self.name,
            voice=voice or self.model_path.stem,
        )


class KokoroTtsAdapter:
    """Optional local Kokoro-82M TTS adapter (lazy import; no auto-download)."""

    def __init__(self, *, model_path: str | Path = "", voice: str = "af_heart") -> None:
        self.name = "kokoro"
        self.model_path = Path(model_path) if model_path else None
        self.voice = voice

    def synthesize(self, text: str, *, voice: str = "") -> SynthesisResult:  # noqa: ARG002
        try:
            import kokoro  # type: ignore[import-not-found]  # noqa: F401
        except ImportError as exc:
            raise VoiceDependencyError(
                "kokoro is not installed. Use mock/piper or install kokoro inside "
                "~/Documents/J.A.R.V.I.S/tools/ after reviewing size requirements."
            ) from exc
        if self.model_path is None or not self.model_path.exists():
            raise VoiceModelError(
                f"Kokoro model files not found at '{self.model_path or '<unset>'}'. "
                "Automatic downloads are disabled."
            )
        raise VoiceDependencyError(
            "Kokoro runtime synthesis requires approved local model files and pipeline setup."
        )


class ElevenLabsTtsAdapter:
    """Strictly optional cloud TTS adapter for ElevenLabs (stdlib HTTPS only)."""

    def __init__(
        self,
        *,
        api_key: str = "",
        voice_id: str = "",
        model_id: str = "eleven_flash_v2_5",
        base_url: str = "https://api.elevenlabs.io/v1",
        timeout: float = 30.0,
    ) -> None:
        self.name = "elevenlabs"
        self._api_key = api_key
        self.voice_id = voice_id
        self.model_id = model_id
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def synthesize(self, text: str, *, voice: str = "") -> SynthesisResult:
        if not text.strip():
            return SynthesisResult(audio_bytes=b"", engine=self.name, voice=voice)
        if not self._api_key:
            raise VoiceDependencyError(
                "ELEVENLABS_API_KEY is not set. ElevenLabs is optional; use local TTS or configure .env."
            )
        target_voice = voice or self.voice_id
        if not target_voice:
            raise VoiceDependencyError(
                "ELEVENLABS_VOICE_ID is not set."
            )
        url = f"{self.base_url}/text-to-speech/{target_voice}"
        payload = json.dumps({"text": text, "model_id": self.model_id}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "xi-api-key": self._api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                audio = resp.read()
        except urllib.error.HTTPError as exc:
            err = redact_secrets(f"ElevenLabs HTTP {exc.code}: {exc.reason}", (self._api_key,))
            raise VoiceError(err) from exc
        except OSError as exc:
            err = redact_secrets(f"ElevenLabs unavailable: {exc}", (self._api_key,))
            raise VoiceError(err) from exc

        return SynthesisResult(
            audio_bytes=audio,
            sample_rate=44100,
            audio_format="mp3",
            engine=self.name,
            voice=target_voice,
        )
