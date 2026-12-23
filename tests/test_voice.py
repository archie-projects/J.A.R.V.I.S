"""Automated tests for src/voice subsystem and terminal voice CLI."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import MockProvider  # noqa: E402
from src.runtime import JarvisOrchestrator, ToolRegistry  # noqa: E402
from src.voice import (  # noqa: E402
    AudioDeviceError,
    ElevenLabsTtsAdapter,
    EnergyVad,
    FasterWhisperAdapter,
    KokoroTtsAdapter,
    MockAudioInput,
    MockAudioPlayer,
    MockSttEngine,
    MockTtsEngine,
    OpenWakeWordAdapter,
    PiperTtsAdapter,
    PushToTalkTrigger,
    SileroVadAdapter,
    TranscriptWakeWord,
    VoiceConfig,
    VoiceDependencyError,
    VoiceModelError,
    VoiceSession,
    VoiceState,
    WhisperCppAdapter,
    list_audio_devices,
    parse_pactl_short,
    pcm_s16le_rms,
    resolve_device,
)


def _pcm_tone(amplitude: int, samples: int = 480) -> bytes:
    """Create a constant-amplitude PCM s16le frame (30 ms at 16 kHz = 480 samples)."""
    return struct.pack(f"<{samples}h", *([amplitude] * samples))


class TestAudioDevicesAndIO(unittest.TestCase):
    def test_parse_and_list_devices_filters_monitors(self) -> None:
        sources_out = (
            "61\talsa_output.speaker.monitor\tPipeWire\ts32le 2ch 48000Hz\tSUSPENDED\n"
            "62\talsa_input.mic1\tPipeWire\ts32le 4ch 48000Hz\tSUSPENDED\n"
        )
        sinks_out = "125\tbluez_output.buds\tPipeWire\ts16le 2ch 48000Hz\tRUNNING\n"

        def _runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            if cmd == ["pactl", "get-default-source"]:
                return subprocess.CompletedProcess(cmd, 0, "alsa_input.mic1\n", "")
            if cmd == ["pactl", "get-default-sink"]:
                return subprocess.CompletedProcess(cmd, 0, "bluez_output.buds\n", "")
            if cmd == ["pactl", "list", "short", "sources"]:
                return subprocess.CompletedProcess(cmd, 0, sources_out, "")
            return subprocess.CompletedProcess(cmd, 0, sinks_out, "")

        inputs, outputs = list_audio_devices(runner=_runner, which_fn=lambda _n: "/usr/bin/pactl")
        self.assertEqual(len(inputs), 1)
        self.assertEqual(inputs[0].name, "alsa_input.mic1")
        self.assertTrue(inputs[0].is_default)
        self.assertEqual(outputs[0].name, "bluez_output.buds")
        self.assertEqual(resolve_device(outputs, "buds"), outputs[0])

        with_mon, _ = list_audio_devices(
            include_monitors=True, runner=_runner, which_fn=lambda _n: "/usr/bin/pactl"
        )
        self.assertEqual(len(with_mon), 2)
        self.assertTrue(with_mon[0].is_monitor)

    def test_missing_pactl_raises_audio_device_error(self) -> None:
        with self.assertRaises(AudioDeviceError):
            list_audio_devices(which_fn=lambda _n: None)

    def test_parse_pactl_short_ignores_blank_and_malformed(self) -> None:
        devices = parse_pactl_short("\nmalformed\n10\tdev_a\tPipeWire\n", "input")
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].id, "10")

    def test_audio_input_errors(self) -> None:
        mic = MockAudioInput([], fail_on_start=True)
        with self.assertRaises(AudioDeviceError):
            mic.start()

        not_started = MockAudioInput([])
        with self.assertRaises(AudioDeviceError):
            not_started.read_frame(960)


class TestVadAndWakeWord(unittest.TestCase):
    def test_energy_vad_detects_speech_and_silence(self) -> None:
        silent = _pcm_tone(0)
        loud = _pcm_tone(4000)
        self.assertEqual(pcm_s16le_rms(silent), 0.0)
        self.assertGreater(pcm_s16le_rms(loud), 0.1)

        vad = EnergyVad(threshold=0.02)
        self.assertFalse(vad.is_speech(silent))
        self.assertTrue(vad.is_speech(loud))

    def test_silero_vad_reports_missing_dependency(self) -> None:
        vad = SileroVadAdapter()
        with self.assertRaises(VoiceDependencyError):
            vad.is_speech(_pcm_tone(1000))

    def test_push_to_talk_and_transcript_wake_word(self) -> None:
        ptt = PushToTalkTrigger("jarvis")
        self.assertFalse(ptt.detect_frame(b""))
        ptt.trigger()
        self.assertTrue(ptt.detect_frame(b""))
        self.assertFalse(ptt.detect_frame(b""))

        tw = TranscriptWakeWord("jarvis")
        self.assertEqual(tw.match_and_strip("Hey Jarvis, open firefox"), (True, "open firefox"))
        self.assertEqual(tw.match_and_strip("Open firefox"), (False, "Open firefox"))

    def test_openwakeword_reports_missing_dependency(self) -> None:
        adapter = OpenWakeWordAdapter(wake_phrase="jarvis", model_path="/nonexistent/model.onnx")
        with patch.dict(sys.modules, {"openwakeword.model": None}):
            with self.assertRaises(VoiceDependencyError):
                adapter.detect_frame(_pcm_tone(100))


class TestSttAndTtsAdapters(unittest.TestCase):
    def test_stt_missing_dependencies_and_models(self) -> None:
        fw = FasterWhisperAdapter(model_size="base.en", model_path="/nonexistent")
        with self.assertRaises((VoiceDependencyError, VoiceModelError)):
            fw.transcribe(_pcm_tone(500))

        with patch("src.voice.stt.shutil.which", return_value=None):
            wc = WhisperCppAdapter(model_path="/nonexistent.bin")
            with self.assertRaises(VoiceDependencyError):
                wc.transcribe(_pcm_tone(500))

        with patch("src.voice.stt.shutil.which", return_value="/usr/bin/whisper-cli"):
            wc2 = WhisperCppAdapter(model_path="/nonexistent.bin")
            with self.assertRaises(VoiceModelError):
                wc2.transcribe(_pcm_tone(500))

    def test_tts_missing_dependencies_and_models(self) -> None:
        with patch.object(PiperTtsAdapter, "_resolve_binary", return_value=None):
            piper = PiperTtsAdapter(model_path="/nonexistent.onnx")
            with self.assertRaises(VoiceDependencyError):
                piper.synthesize("hello")

        with patch.object(PiperTtsAdapter, "_resolve_binary", return_value="/usr/bin/piper"):
            piper2 = PiperTtsAdapter(model_path="/nonexistent.onnx")
            with self.assertRaises(VoiceModelError):
                piper2.synthesize("hello")

        kokoro = KokoroTtsAdapter(model_path="/nonexistent")
        with self.assertRaises((VoiceDependencyError, VoiceModelError)):
            kokoro.synthesize("hello")

    def test_elevenlabs_optional_and_redacts_secrets(self) -> None:
        no_key = ElevenLabsTtsAdapter(api_key="", voice_id="v1")
        with self.assertRaises(VoiceDependencyError):
            no_key.synthesize("hello")

        fake_resp = MagicMock()
        fake_resp.read.return_value = b"FAKE_MP3"
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        adapter = ElevenLabsTtsAdapter(api_key="sk-eleven-secret-1234", voice_id="voice1")
        with patch("src.voice.tts.urllib.request.urlopen", return_value=fake_resp):
            res = adapter.synthesize("Good day.")
            self.assertEqual(res.audio_bytes, b"FAKE_MP3")
            self.assertEqual(res.audio_format, "mp3")

        with patch(
            "src.voice.tts.urllib.request.urlopen",
            side_effect=OSError("bad key sk-eleven-secret-1234"),
        ):
            with self.assertRaises(Exception) as ctx:
                adapter.synthesize("hi")
            self.assertNotIn("sk-eleven-secret-1234", str(ctx.exception))


class TestVoiceSessionIntegration(unittest.TestCase):
    def _make_frames(self) -> list[bytes]:
        # 8 speech frames (240 ms) + 4 silent frames (120 ms) to trigger endpointing.
        return [_pcm_tone(5000)] * 8 + [_pcm_tone(0)] * 4

    def test_full_turn_reuses_orchestrator_and_emits_states(self) -> None:
        states: list[VoiceState] = []
        cfg = VoiceConfig(
            frame_duration_ms=30,
            silence_timeout_ms=90,
            min_speech_ms=120,
            vad_threshold=0.02,
        )
        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        player = MockAudioPlayer()
        tts = MockTtsEngine()
        session = VoiceSession(
            orch,
            audio_input=MockAudioInput(self._make_frames()),
            audio_player=player,
            vad=EnergyVad(threshold=0.02),
            stt=MockSttEngine(["Hello JARVIS."]),
            tts=tts,
            wake_word=PushToTalkTrigger("jarvis"),
            config=cfg,
            on_state=lambda s, _d: states.append(s),
        )
        outcome = session.run_turn()
        self.assertFalse(outcome.skipped)
        self.assertFalse(outcome.interrupted)
        self.assertIn("Good day", outcome.reply)
        self.assertEqual(len(tts.spoken), 1)
        self.assertEqual(len(player.played), 1)
        self.assertIn(VoiceState.LISTENING, states)
        self.assertIn(VoiceState.TRANSCRIBING, states)
        self.assertIn(VoiceState.THINKING, states)
        self.assertIn(VoiceState.SPEAKING, states)
        self.assertEqual(states[-1], VoiceState.IDLE)
        # Conversation continuity preserved in Phase D orchestrator context.
        self.assertEqual(len(orch.context), 2)

    def test_transcript_wake_word_filters_non_wake_speech(self) -> None:
        cfg = VoiceConfig(frame_duration_ms=30, silence_timeout_ms=90, min_speech_ms=120)
        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        session = VoiceSession(
            orch,
            audio_input=MockAudioInput(self._make_frames()),
            audio_player=MockAudioPlayer(),
            vad=EnergyVad(threshold=0.02),
            stt=MockSttEngine(["background chatter"]),
            tts=MockTtsEngine(),
            wake_word=TranscriptWakeWord("jarvis"),
            config=cfg,
        )
        out = session.run_turn()
        self.assertTrue(out.skipped)
        self.assertEqual(len(orch.context), 0)

    def test_interruption_and_clean_shutdown(self) -> None:
        cfg = VoiceConfig(frame_duration_ms=30, silence_timeout_ms=90, min_speech_ms=120)
        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        player = MockAudioPlayer(interrupt_next=True)
        mic = MockAudioInput(self._make_frames())
        session = VoiceSession(
            orch,
            audio_input=mic,
            audio_player=player,
            vad=EnergyVad(threshold=0.02),
            stt=MockSttEngine(["Hello JARVIS."]),
            tts=MockTtsEngine(),
            wake_word=PushToTalkTrigger("jarvis"),
            config=cfg,
        )
        out = session.run_turn()
        self.assertTrue(out.interrupted)
        self.assertEqual(session.state, VoiceState.IDLE)

        session.interrupt()
        self.assertGreaterEqual(player.stop_calls, 1)
        self.assertEqual(session.state, VoiceState.INTERRUPTED)

        session.shutdown()
        self.assertTrue(mic.stopped)
        self.assertEqual(session.state, VoiceState.STOPPED)
        self.assertTrue(session.run_turn().skipped)

    def test_voice_cli_show_config_redacts_and_show_models(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.interfaces.voice_cli", "--show-config"],
            cwd=PROJECT_ROOT,
            env={"PATH": "/usr/bin:/bin", "ELEVENLABS_API_KEY": "sk-eleven-never-show"},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["voice"]["elevenlabs_api_key"], "<set>")
        self.assertNotIn("sk-eleven-never-show", proc.stdout)

        models_proc = subprocess.run(
            [sys.executable, "-m", "src.interfaces.voice_cli", "--show-models"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(models_proc.returncode, 0, models_proc.stderr)
        models = json.loads(models_proc.stdout)
        self.assertIn("faster-whisper-base.en", models)
        self.assertIn("piper-en_US-lessac-medium", models)


if __name__ == "__main__":
    unittest.main()
