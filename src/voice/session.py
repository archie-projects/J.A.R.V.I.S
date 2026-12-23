"""Voice session manager connecting audio pipeline to the Phase D JarvisOrchestrator."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable

from src.runtime import JarvisOrchestrator

from .audio_io import AudioInputStream, AudioPlayer
from .models import VoiceConfig, VoiceError, VoiceState
from .stt import SttEngine
from .tts import TtsEngine
from .vad import VadEngine
from .wake_word import TranscriptWakeWord, WakeWordEngine

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def split_speech_chunks(text: str, *, max_chars: int = 240) -> list[str]:
    """Split long replies on sentence boundaries for responsive, interruptible TTS."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]
    chunks: list[str] = []
    current = ""
    for sentence in _SENTENCE_SPLIT_RE.split(cleaned):
        if not sentence:
            continue
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= max_chars:
            current = f"{current} {sentence}"
        else:
            chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks

StateCallback = Callable[[VoiceState, str], None]


@dataclass(frozen=True)
class VoiceTurnOutcome:
    """Result of a single voice interaction turn."""

    transcript: str
    reply: str
    interrupted: bool = False
    skipped: bool = False
    error: str | None = None


class VoiceSession:
    """Coordinates wake -> capture -> VAD -> STT -> Orchestrator -> TTS -> playback.

    Reuses the existing Phase D `JarvisOrchestrator` without duplicating AI logic.
    """

    def __init__(
        self,
        orchestrator: JarvisOrchestrator,
        *,
        audio_input: AudioInputStream,
        audio_player: AudioPlayer,
        vad: VadEngine,
        stt: SttEngine,
        tts: TtsEngine,
        wake_word: WakeWordEngine,
        config: VoiceConfig | None = None,
        on_state: StateCallback | None = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.audio_input = audio_input
        self.audio_player = audio_player
        self.vad = vad
        self.stt = stt
        self.tts = tts
        self.wake_word = wake_word
        self.config = config or VoiceConfig()
        self._on_state = on_state

        self._state = VoiceState.IDLE
        self._stop_event = threading.Event()
        self._interrupt_event = threading.Event()
        self._lock = threading.Lock()
        self._transcript_wake = (
            wake_word if isinstance(wake_word, TranscriptWakeWord) else None
        )

    @property
    def state(self) -> VoiceState:
        return self._state

    def _set_state(self, new_state: VoiceState, detail: str = "") -> None:
        self._state = new_state
        if self._on_state is not None:
            self._on_state(new_state, detail)

    def interrupt(self) -> None:
        """Interrupt active speech playback or capture and return to listening."""
        self._interrupt_event.set()
        self.audio_player.stop()
        self._set_state(VoiceState.INTERRUPTED, "Interrupted")

    def shutdown(self) -> None:
        """Cleanly stop capture, playback, and session state."""
        self._stop_event.set()
        self._interrupt_event.set()
        try:
            self.audio_player.stop()
        finally:
            try:
                self.audio_input.stop()
            finally:
                self._set_state(VoiceState.STOPPED, "Session closed")

    def capture_utterance(self) -> bytes:
        """Capture PCM frames until VAD detects end-of-speech, silence, or stop."""
        frame_bytes = max(
            2,
            int(self.config.sample_rate * (self.config.frame_duration_ms / 1000.0))
            * 2
            * self.config.channels,
        )
        max_frames = max(
            1,
            int((self.config.max_utterance_seconds * 1000.0) / self.config.frame_duration_ms),
        )
        silence_frames_limit = max(
            1,
            int(self.config.silence_timeout_ms / self.config.frame_duration_ms),
        )
        min_speech_frames = max(
            1,
            int(self.config.min_speech_ms / self.config.frame_duration_ms),
        )

        self.vad.reset()
        self._set_state(VoiceState.LISTENING, "Listening for speech...")
        captured = bytearray()
        speech_frames = 0
        silent_frames = 0

        self.audio_input.start()
        try:
            for _ in range(max_frames):
                if self._stop_event.is_set() or self._interrupt_event.is_set():
                    break
                frame = self.audio_input.read_frame(frame_bytes)
                if not frame:
                    break
                is_speech = self.vad.is_speech(frame, sample_rate=self.config.sample_rate)
                if is_speech:
                    captured.extend(frame)
                    speech_frames += 1
                    silent_frames = 0
                elif speech_frames > 0:
                    captured.extend(frame)
                    silent_frames += 1
                    if silent_frames >= silence_frames_limit:
                        break
        finally:
            self.audio_input.stop()

        if speech_frames < min_speech_frames:
            return b""
        return bytes(captured)

    def run_turn(self, *, pcm_override: bytes | None = None) -> VoiceTurnOutcome:
        """Execute one complete voice turn reusing `self.orchestrator`."""
        with self._lock:
            if self._stop_event.is_set():
                return VoiceTurnOutcome("", "", skipped=True)
            self._interrupt_event.clear()

        try:
            pcm = self.capture_utterance() if pcm_override is None else pcm_override
            if self._stop_event.is_set():
                return VoiceTurnOutcome("", "", skipped=True)
            if self._interrupt_event.is_set():
                self._set_state(VoiceState.IDLE, "Ready")
                return VoiceTurnOutcome("", "", interrupted=True)
            if not pcm:
                self._set_state(VoiceState.IDLE, "No speech detected")
                return VoiceTurnOutcome("", "", skipped=True)

            self._set_state(VoiceState.TRANSCRIBING, f"Transcribing via {self.stt.name}...")
            transcript = self.stt.transcribe(pcm, sample_rate=self.config.sample_rate)
            text = transcript.text.strip()
            if not text:
                self._set_state(VoiceState.IDLE, "Empty transcript")
                return VoiceTurnOutcome("", "", skipped=True)

            if self._transcript_wake is not None:
                matched, stripped = self._transcript_wake.match_and_strip(text)
                if not matched:
                    self._set_state(VoiceState.IDLE, f"Ignored (no wake word '{self.wake_word.wake_phrase}')")
                    return VoiceTurnOutcome(text, "", skipped=True)
                text = stripped
                if not text:
                    self._set_state(VoiceState.IDLE, "Wake word heard; awaiting command")
                    return VoiceTurnOutcome(transcript.text, "", skipped=True)

            self._set_state(VoiceState.THINKING, "Thinking...")
            turn = self.orchestrator.handle_user_message(text)
            reply = turn.reply.strip()

            if not reply:
                self._set_state(VoiceState.IDLE, "Ready")
                return VoiceTurnOutcome(text, "")

            if self._stop_event.is_set() or self._interrupt_event.is_set():
                self._set_state(VoiceState.IDLE, "Interrupted before speaking")
                return VoiceTurnOutcome(text, reply, interrupted=True)

            self._set_state(VoiceState.SPEAKING, f"Speaking via {self.tts.name}...")
            for chunk in split_speech_chunks(reply):
                if self._stop_event.is_set() or self._interrupt_event.is_set():
                    self._set_state(VoiceState.IDLE, "Speech interrupted")
                    return VoiceTurnOutcome(text, reply, interrupted=True)
                synth = self.tts.synthesize(chunk, voice=self.config.tts_voice)
                completed = self.audio_player.play(synth)
                if not completed or self._interrupt_event.is_set():
                    self._set_state(VoiceState.IDLE, "Speech interrupted")
                    return VoiceTurnOutcome(text, reply, interrupted=True)

            self._set_state(VoiceState.IDLE, "Ready")
            return VoiceTurnOutcome(text, reply)
        except VoiceError as exc:
            logger.warning("Voice turn error: %s", exc)
            self._set_state(VoiceState.ERROR, str(exc))
            return VoiceTurnOutcome("", "", error=str(exc))
