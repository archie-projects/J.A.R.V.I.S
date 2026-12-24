"""Automated tests for Phase F5 upstream Pipecat + NVIDIA voice pipeline."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.audit import AuditStore  # noqa: E402
from src.brain import MockProvider, ToolSpec  # noqa: E402
from src.runtime import JarvisOrchestrator, ToolDispatcher, ToolExecutionResult, ToolRegistry  # noqa: E402
from src.ui import HudBridgeService  # noqa: E402
from src.voice.pipecat_config import (  # noqa: E402
    DEFAULT_NVIDIA_ASR_FUNCTION_ID,
    DEFAULT_NVIDIA_LLM_MODEL,
    DEFAULT_NVIDIA_TTS_FUNCTION_ID,
    PIPELINE_AUDIO_IN_SAMPLE_RATE,
    PIPELINE_AUDIO_OUT_SAMPLE_RATE,
    PipecatVoiceConfig,
)
from src.voice.pipecat_pipeline import nemotron_speech_text_transform, resolve_service_modes  # noqa: E402
from src.voice.pipecat_tools import make_dispatcher_handler  # noqa: E402
from src.voice.pipewire_transport import WakeGateController  # noqa: E402


class TestPipecatConfigAndRouting(unittest.TestCase):
    def test_defaults_match_blueprint_v240_and_redact_secrets(self) -> None:
        cfg = PipecatVoiceConfig.from_env({"NVIDIA_API_KEY": "nvapi-super-secret-xyz"})
        self.assertEqual(cfg.asr_function_id, DEFAULT_NVIDIA_ASR_FUNCTION_ID)
        self.assertEqual(cfg.tts_function_id, DEFAULT_NVIDIA_TTS_FUNCTION_ID)
        self.assertEqual(cfg.nvidia_llm_model, DEFAULT_NVIDIA_LLM_MODEL)
        self.assertEqual(cfg.audio_in_sample_rate, PIPELINE_AUDIO_IN_SAMPLE_RATE)
        self.assertEqual(cfg.audio_out_sample_rate, PIPELINE_AUDIO_OUT_SAMPLE_RATE)
        self.assertEqual(cfg.audio_out_sample_rate, 22050)
        self.assertFalse(cfg.enable_thinking)
        safe = cfg.safe_dict()
        self.assertEqual(safe["nvidia_api_key"], "<set>")
        self.assertNotIn("nvapi-super-secret-xyz", str(safe))

    def test_resolve_service_modes_cloud_auto_and_local(self) -> None:
        cfg_nv = PipecatVoiceConfig(backend="nvidia", nvidia_api_key="nvapi-test")
        self.assertEqual(
            resolve_service_modes(cfg_nv, nvidia_speech_ok=True),
            ("nvidia", "nvidia", "nvidia"),
        )
        with self.assertRaises(ValueError):
            resolve_service_modes(PipecatVoiceConfig(backend="nvidia", nvidia_api_key=""))

        cfg_auto = PipecatVoiceConfig(backend="auto", nvidia_api_key="nvapi-test")
        self.assertEqual(
            resolve_service_modes(cfg_auto, nvidia_speech_ok=True),
            ("nvidia", "nvidia", "nvidia"),
        )
        stt, llm, tts = resolve_service_modes(cfg_auto, nvidia_speech_ok=False)
        self.assertEqual(stt, "moonshine")
        self.assertEqual(llm, "nvidia")
        self.assertIn(tts, ("kokoro", "nvidia"))

        cfg_local = PipecatVoiceConfig(backend="local", nvidia_api_key="nvapi-test")
        self.assertEqual(resolve_service_modes(cfg_local), ("moonshine", "nvidia", "kokoro"))

    def test_speech_text_transform_strips_reserved_chars(self) -> None:
        raw = "Sure! **Check** <b>this</b> {AH0} `#note`."
        cleaned = asyncio.run(nemotron_speech_text_transform(raw, "text"))
        self.assertNotIn("*", cleaned)
        self.assertNotIn("{", cleaned)
        self.assertNotIn("}", cleaned)
        self.assertNotIn("<b>", cleaned)
        self.assertNotIn("#", cleaned)
        self.assertNotIn("`", cleaned)
        self.assertIn("Check", cleaned)


class TestWakeGateSingleMicController(unittest.TestCase):
    def test_gate_open_followup_idle_timeout_and_cooldown(self) -> None:
        events: list[tuple[bool, str]] = []
        gate = WakeGateController(
            idle_timeout_seconds=5.0,
            cooldown_seconds=0.3,
            on_gate_change=lambda o, r: events.append((o, r)),
        )
        self.assertFalse(gate.is_open)
        self.assertTrue(gate.open_gate("wake:hey jarvis"))
        self.assertTrue(gate.is_open)
        self.assertFalse(gate.open_gate("wake:hey jarvis"))  # already open
        gate.touch()
        self.assertTrue(gate.close_gate("idle_timeout"))
        self.assertFalse(gate.is_open)
        # Immediate re-trigger blocked by cooldown
        self.assertFalse(gate.open_gate("wake:hey jarvis"))
        # PTT bypasses cooldown
        self.assertTrue(gate.open_gate("push_to_talk", bypass_cooldown=True))
        self.assertTrue(gate.close_gate("user_closed"))
        time.sleep(0.32)
        self.assertTrue(gate.open_gate("wake:hey jarvis"))
        self.assertEqual(events[0], (True, "wake:hey jarvis"))


class TestPipecatToolsAndHudBridge(unittest.TestCase):
    def test_tool_handler_routes_through_dispatcher_and_audits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            audit = AuditStore(Path(td) / "audit.db")
            registry = ToolRegistry()
            registry.register(
                ToolSpec(
                    name="list_windows",
                    description="List open windows",
                    parameters={"type": "object", "properties": {}, "required": []},
                    category="observe",
                ),
                lambda _args: ToolExecutionResult(ok=True, tool="list_windows", data={"windows": ["kitty"]}),
                is_action=False,
            )
            dispatcher = ToolDispatcher(registry, audit_store=audit)
            captured: list[dict] = []

            async def _cb(payload: dict) -> None:
                captured.append(payload)

            params = MagicMock()
            params.arguments = {}
            params.tool_call_id = "call_1"
            params.result_callback = _cb

            handler = make_dispatcher_handler("list_windows", dispatcher)
            asyncio.run(handler(params))
            self.assertEqual(len(captured), 1)
            self.assertTrue(captured[0]["ok"])
            self.assertEqual(captured[0]["data"]["windows"], ["kitty"])
            self.assertEqual(len(audit.recent(limit=5)), 1)

            # Unregistered tool must be blocked centrally by ToolDispatcher.
            bad_captured: list[dict] = []

            async def _bad_cb(payload: dict) -> None:
                bad_captured.append(payload)

            bad_params = MagicMock()
            bad_params.arguments = {}
            bad_params.tool_call_id = "call_2"
            bad_params.result_callback = _bad_cb
            bad_handler = make_dispatcher_handler("sudo_exec", dispatcher)
            asyncio.run(bad_handler(bad_params))
            self.assertFalse(bad_captured[0]["ok"])
            self.assertTrue(bad_captured[0]["refused"])

    def test_hud_bridge_wires_pipecat_runtime_events_and_controls(self) -> None:
        emitted: list[tuple[str, dict]] = []
        fake_pc = MagicMock()
        fake_pc.config = PipecatVoiceConfig(wake_enabled=True)
        fake_pc.mic_enabled = False
        fake_pc.wake_active = False
        fake_pc.start.return_value = True
        fake_pc.status_dict.return_value = {
            "engine": "pipecat",
            "running": True,
            "mic_enabled": False,
            "wake_active": False,
            "modes": {"stt": "moonshine", "llm": "nvidia", "tts": "kokoro"},
            "last_latency_ms": 812.5,
            "error": None,
        }

        orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
        bridge = HudBridgeService(
            orch,
            pipecat_runtime=fake_pc,
            broadcast_fn=lambda t, p: emitted.append((t, p)),
        )

        st = bridge.voice_status()
        self.assertTrue(st["ready"])
        self.assertEqual(st["engine"], "pipecat")
        self.assertEqual(st["stt_engine"], "moonshine")
        self.assertEqual(st["tts_engine"], "kokoro")

        bridge.handle_message({"type": "voice_start"})
        fake_pc.start.assert_called_once_with(enable_mic=True)

        bridge.handle_message({"type": "voice_ptt"})
        fake_pc.trigger_ptt.assert_called_once()

        bridge.handle_message({"type": "interrupt"})
        fake_pc.interrupt.assert_called_once()

        bridge.handle_message({"type": "voice_stop"})
        fake_pc.set_mic_enabled.assert_called_with(False)

        bridge.on_partial_transcript("Hey Jar")
        bridge.on_final_transcript("Hey Jarvis, list windows.")
        bridge.on_assistant_voice_text("You have kitty open.")
        self.assertTrue(any(t == "transcript" and p.get("partial") is True for t, p in emitted))
        self.assertTrue(any(t == "chat_append" and p.get("role") == "user" for t, p in emitted))
        self.assertTrue(any(t == "chat_append" and p.get("role") == "assistant" for t, p in emitted))


if __name__ == "__main__":
    unittest.main()
