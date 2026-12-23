"""Tests for Phase F4.1 WakeWordListener, amplitude propagation, and hybrid voice flow."""

from __future__ import annotations

import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import MockProvider  # noqa: E402
from src.runtime import JarvisOrchestrator, ToolRegistry  # noqa: E402
from src.ui import HudBridgeService  # noqa: E402
from src.voice import (  # noqa: E402
    AudioDeviceError,
    EnergyVad,
    MockAudioInput,
    MockAudioPlayer,
    MockSttEngine,
    MockTtsEngine,
    OpenWakeWordAdapter,
    PiperTtsAdapter,
    PushToTalkTrigger,
    VoiceConfig,
    VoiceSession,
    VoiceState,
    WakeWordListener,
)


def _tone(amp: int, samples: int = 1280) -> bytes:
    return struct.pack(f"<{samples}h", *([amp] * samples))


class _FakeWakeEngine:
    def __init__(self, trigger_on_call: int = 2) -> None:
        self.wake_phrase = "hey jarvis"
        self.trigger_on_call = trigger_on_call
        self.calls = 0
        self.resets = 0

    def detect_frame(self, _pcm_frame: bytes) -> bool:
        self.calls += 1
        return self.calls == self.trigger_on_call

    def reset(self) -> None:
        self.resets += 1


class TestWakeWordListenerAndHybridFlow(unittest.TestCase):
    def test_full_wake_word_to_response_and_return_to_idle(self) -> None:
        amps: list[float] = []
        turns: list[tuple[str, str]] = []
        states: list[VoiceState] = []
        turn_done = threading.Event()

        def _on_turn(tr: str, rep: str) -> None:
            turns.append((tr, rep))
            turn_done.set()

        cfg = VoiceConfig(
            frame_duration_ms=30,
            silence_timeout_ms=90,
            min_speech_ms=60,
            vad_threshold=0.02,
            wake_word_engine="openwakeword",
            stt_engine="mock",
            tts_engine="mock",
        )
        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        command_frames = [_tone(6000, 480)] * 4 + [_tone(0, 480)] * 4
        wake_frames = [_tone(3000)] * 3 + [_tone(0)] * 10
        player = MockAudioPlayer()
        tts = MockTtsEngine()

        session = VoiceSession(
            orch,
            audio_input=MockAudioInput(command_frames),
            audio_player=player,
            vad=EnergyVad(threshold=0.02),
            stt=MockSttEngine(["Hello JARVIS."]),
            tts=tts,
            wake_word=PushToTalkTrigger("hey jarvis"),
            config=cfg,
            on_state=lambda s, _d: states.append(s),
        )
        wake_engine = _FakeWakeEngine(trigger_on_call=2)
        feed_idx = 0

        def _factory() -> MockAudioInput:
            nonlocal feed_idx
            feed_idx += 1
            return MockAudioInput(wake_frames if feed_idx == 1 else [_tone(0)] * 50)

        listener = WakeWordListener(
            session=session,
            audio_input_factory=_factory,
            wake_engine=wake_engine,
            cooldown_seconds=5.0,
            on_amplitude=amps.append,
            on_state=lambda s, _d: states.append(s),
            on_turn=_on_turn,
        )
        try:
            listener.start(enabled=True)
            self.assertTrue(turn_done.wait(timeout=3.0), "Wake-word turn did not finish")
            self.assertEqual(len(turns), 1)
            self.assertEqual(turns[0][0], "Hello JARVIS.")
            self.assertIn("Good day", turns[0][1])
            self.assertTrue(any(a > 0.0 for a in amps))
            self.assertGreaterEqual(wake_engine.resets, 1)
            self.assertEqual(len(tts.spoken), 1)
            self.assertEqual(len(player.played), 1)
        finally:
            listener.shutdown()
        self.assertFalse(listener.mic_enabled)
        self.assertEqual(session.state, VoiceState.STOPPED)

    def test_pause_resume_and_reconnect_on_device_disconnect(self) -> None:
        states: list[tuple[VoiceState, str]] = []
        attempts = 0

        def _flaky_factory() -> MockAudioInput:
            nonlocal attempts
            attempts += 1
            return MockAudioInput([], fail_on_start=True)

        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        session = VoiceSession(
            orch,
            audio_input=MockAudioInput([]),
            audio_player=MockAudioPlayer(),
            vad=EnergyVad(),
            stt=MockSttEngine([]),
            tts=MockTtsEngine(),
            wake_word=PushToTalkTrigger(),
        )
        listener = WakeWordListener(
            session=session,
            audio_input_factory=_flaky_factory,
            wake_engine=_FakeWakeEngine(trigger_on_call=99),
            reconnect_delay_seconds=0.1,
            on_state=lambda s, d: states.append((s, d)),
        )
        try:
            listener.start(enabled=True)
            time.sleep(0.25)
            self.assertGreaterEqual(attempts, 2)
            listener.pause()
            self.assertFalse(listener.mic_enabled)
            self.assertTrue(any(s == VoiceState.ERROR for s, _ in states))
        finally:
            listener.shutdown()

    def test_bridge_propagates_mic_enabled_and_amplitude(self) -> None:
        events: list[tuple[str, dict]] = []
        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        bridge = HudBridgeService(
            orch,
            voice_config=VoiceConfig(wake_word_engine="openwakeword", stt_engine="faster_whisper", tts_engine="piper"),
            broadcast_fn=lambda t, p: events.append((t, p)),
        )
        bridge.on_amplitude(0.42)
        self.assertTrue(any(t == "amplitude" and p["level"] == 0.42 for t, p in events))

        fake_listener = MagicMock()
        fake_listener.mic_enabled = True
        bridge.wake_listener = fake_listener
        bridge.voice_session = MagicMock()
        bridge.on_voice_state(VoiceState.LISTENING, "Listening")
        vs = [p for t, p in events if t == "voice_state"][-1]
        self.assertTrue(vs["mic_enabled"])
        self.assertTrue(vs["wake_active"])

        bridge.handle_message({"type": "voice_stop"})
        fake_listener.pause.assert_called_once()

    def test_piper_sample_rate_metadata_and_openwakeword_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            model = Path(td) / "voice.onnx"
            meta = Path(td) / "voice.onnx.json"
            model.write_bytes(b"fake")
            meta.write_text('{"audio": {"sample_rate": 16000}}', encoding="utf-8")
            piper = PiperTtsAdapter(model_path=model)
            self.assertEqual(piper._sample_rate(), 16000)

        oww = OpenWakeWordAdapter(wake_phrase="hey jarvis", model_path="/nonexistent/hey_jarvis.onnx")
        self.assertEqual(oww.wake_phrase, "hey jarvis")


if __name__ == "__main__":
    unittest.main()
