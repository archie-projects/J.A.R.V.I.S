"""Dedicated PipeWire notification cue & serialized TTS alert player.

Keeps spoken background alerts completely isolated from the active Pipecat
conversation stream:
  - Serializes playback under a mutex so alerts never overlap each other.
  - Respects `is_conversation_active_fn` (skips non-critical voice alerts while
    the user is speaking/listening/thinking/speaking).
  - Supports immediate cancellation via `stop_now()`.
  - Uses `pw-play` (soft chime tone) + optional local TTS (`piper` or custom fn).
"""

from __future__ import annotations

import logging
import math
import shutil
import struct
import subprocess
import threading
import time
from typing import Callable

from .audio_io import make_parent_death_preexec

logger = logging.getLogger(__name__)


def generate_chime_pcm(
    *,
    sample_rate: int = 22050,
    freq_hz: float = 660.0,
    duration_ms: int = 140,
    volume: float = 0.16,
) -> bytes:
    """Synthesize a clean, gentle s16le mono sine chime with fade envelope (stdlib only)."""
    n_samples = max(1, int(sample_rate * duration_ms / 1000.0))
    fade = max(1, int(n_samples * 0.15))
    buf = bytearray(n_samples * 2)
    amp = max(0.0, min(0.8, float(volume))) * 32767.0
    for i in range(n_samples):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i >= n_samples - fade:
            env = (n_samples - i) / fade
        val = int(math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)) * amp * env)
        struct.pack_into("<h", buf, i * 2, max(-32768, min(32767, val)))
    return bytes(buf)


class VoiceCuePlayer:
    """Non-overlapping PipeWire cue/TTS player for proactive VoiceNotificationChannel."""

    def __init__(
        self,
        *,
        output_device: str = "",
        sample_rate: int = 22050,
        enabled: bool = True,
        tts_fn: Callable[[str], bytes | None] | None = None,
        is_conversation_active_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.output_device = output_device
        self.sample_rate = int(sample_rate)
        self.enabled = bool(enabled)
        self._tts_fn = tts_fn
        self._is_active = is_conversation_active_fn
        self._play_lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self.last_play_ms: float | None = None
        self.last_text: str = ""

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if not self.enabled:
            self.stop_now()

    def stop_now(self) -> float:
        t0 = time.monotonic()
        with self._proc_lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=0.3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        return (time.monotonic() - t0) * 1000.0

    def _play_pcm(self, pcm: bytes, *, rate: int | None = None) -> bool:
        if not pcm:
            return False
        pw_play = shutil.which("pw-play")
        if pw_play is None:
            logger.warning("pw-play unavailable; cannot play voice cue.")
            return False
        cmd = [
            pw_play,
            "--raw",
            "--format", "s16",
            "--rate", str(rate or self.sample_rate),
            "--channels", "1",
            "--latency", "50ms",
        ]
        if self.output_device:
            cmd.extend(["--target", self.output_device])
        cmd.append("-")
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=make_parent_death_preexec(),
            )
            with self._proc_lock:
                self._proc = proc
            if proc.stdin is not None:
                proc.stdin.write(pcm)
                proc.stdin.close()
            proc.wait(timeout=15.0)
            return proc.returncode == 0
        except (OSError, BrokenPipeError, subprocess.TimeoutExpired) as exc:
            logger.warning("Voice cue playback error: %s", exc)
            return False
        finally:
            with self._proc_lock:
                self._proc = None

    def play_alert(
        self,
        text: str,
        *,
        critical: bool = False,
        play_chime: bool = True,
    ) -> bool:
        """Play a serialized notification chime and optional spoken alert."""
        if not self.enabled:
            return False
        if not critical and self._is_active is not None and self._is_active():
            return False

        # Non-blocking mutex acquisition prevents overlapping notification speech.
        if not self._play_lock.acquire(blocking=critical, timeout=3.0 if critical else -1):
            return False
        t0 = time.monotonic()
        try:
            ok = False
            if play_chime:
                freq = 880.0 if critical else 660.0
                chime = generate_chime_pcm(sample_rate=self.sample_rate, freq_hz=freq, duration_ms=160 if critical else 120)
                ok = self._play_pcm(chime)
            if self._tts_fn is not None and text.strip():
                spoken = self._tts_fn(text.strip())
                if spoken:
                    ok = self._play_pcm(spoken) or ok
            self.last_text = text.strip()[:200]
            self.last_play_ms = round((time.monotonic() - t0) * 1000.0, 1)
            return ok
        finally:
            self._play_lock.release()
