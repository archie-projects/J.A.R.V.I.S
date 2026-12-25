"""Comprehensive unit, privacy, OCR, interruption, and integration tests for Milestone H."""

from __future__ import annotations

import shutil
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

from src.agent import AgentLoop, AgentTask, AsyncTaskRunner, TaskStatus  # noqa: E402
from src.brain import ConversationTracker, MockProvider, ModelResponse, classify_turn  # noqa: E402
from src.desktop import DesktopResult  # noqa: E402
from src.interfaces.cli import build_orchestrator  # noqa: E402
from src.runtime import RuntimeConfig, ToolDispatcher, ToolRegistry  # noqa: E402
from src.ui import HudBridgeService, parse_client_message  # noqa: E402
from src.vision import (  # noqa: E402
    MultimodalPerceiver,
    VisionConsentPolicy,
    model_supports_vision,
    run_local_ocr,
)
from src.voice import VoiceCuePlayer, generate_chime_pcm  # noqa: E402


def _make_error_png(path: Path, text: str = "ERROR: Connection refused 5432") -> Path:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (680, 120), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf", 28)
    except OSError:
        try:
            font = ImageFont.truetype("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", 28)
        except OSError:
            font = ImageFont.load_default()
    draw.text((24, 40), text, fill=(0, 0, 0), font=font)
    img.save(path, format="PNG")
    return path


class TestConversationTracker(unittest.TestCase):
    """Acceptance A & D: 5+ turns continuity, rolling summary, references, ambiguity."""

    def test_five_turns_continuity_followup_and_ambiguity(self) -> None:
        ct = ConversationTracker(max_recent_turns=4, max_summary_chars=400)
        ct.record_turn("user", "Read ~/Documents/report.md for me")
        ct.record_turn("assistant", "Summary: revenue grew 12% in Q4.")
        ct.record_turn("user", "Also check the previous result")
        ct.record_turn("assistant", "Q4 revenue was 12% higher year-over-year.")
        ct.record_turn("user", "Now summarize that file in two bullets")
        ct.record_turn("assistant", "Done: two bullet summary saved.")

        # Evicted turns rolled into compact summary.
        snap = ct.snapshot()
        self.assertEqual(snap["recent_turn_count"], 4)
        self.assertGreaterEqual(snap["summary_lines"], 1)

        # Turn classification
        self.assertEqual(classify_turn("continue", has_prior_turns=True), "continue")
        self.assertEqual(classify_turn("No, actually use dark mode", has_prior_turns=True), "correction")
        self.assertEqual(classify_turn("What about that file?", has_prior_turns=True), "followup")

        # Single referenced file resolves cleanly
        ref = ct.resolve_reference("Edit that file")
        self.assertFalse(ref.ambiguous)
        self.assertEqual(ref.resolved, "~/Documents/report.md")

        # Adding a second file makes 'that file' honestly ambiguous!
        ct.record_turn("user", "Compare with ~/Documents/budget.xlsx")
        ref_amb = ct.resolve_reference("Delete that file")
        self.assertTrue(ref_amb.ambiguous)
        self.assertIsNone(ref_amb.resolved)
        self.assertEqual(len(ref_amb.candidates), 2)

        # Task ref tracking
        ct.update_task_state("t-101", goal="Research Wayland", status="running")
        blk = ct.format_context_block("continue")
        self.assertIn("t-101", blk)
        self.assertIn("Resolved reference (task): t-101", blk)

    def test_agent_loop_receives_conversation_context(self) -> None:
        ct = ConversationTracker()
        ct.record_turn("user", "Inspect ~/Documents/notes.txt")
        ct.record_turn("assistant", "Found 3 action items.")
        provider = MockProvider([ModelResponse(content="Using ~/Documents/notes.txt.")])
        reg = ToolRegistry()
        loop = AgentLoop(provider, reg, ToolDispatcher(reg), conversation_tracker=ct)
        final = loop.run(AgentTask(task_id="c1", goal="Summarize that file"))
        self.assertEqual(final.status, TaskStatus.COMPLETED)
        prompt = "\n".join(m.content for m in provider.calls[0])
        self.assertIn("notes.txt", prompt)


class TestMultimodalPerception(unittest.TestCase):
    """Acceptance E, F, G: offline OCR, screen+AT-SPI, strict cloud consent gate."""

    def test_vision_capability_detection(self) -> None:
        self.assertFalse(model_supports_vision("nvidia/nemotron-3.5-lightning-30b-a3b"))
        self.assertFalse(model_supports_vision("mock-deterministic-v1"))
        self.assertTrue(model_supports_vision("nvidia/nemotron-3.5-super-vl-120b-a12b"))
        self.assertTrue(model_supports_vision("gpt-4o"))

    @unittest.skipUnless(shutil.which("tesseract"), "tesseract not installed")
    def test_offline_ocr_and_consent_blocked_cloud_upload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img_path = _make_error_png(Path(td) / "err.png", "ERROR: Connection refused")
            ocr = run_local_ocr(img_path)
            self.assertTrue(ocr.ok, ocr.error)
            self.assertIn("<untrusted_mcp_output", ocr.text)
            self.assertIn("connection", ocr.text.lower())

            cloud = MagicMock()
            cloud.model = "nvidia/nemotron-3.5-super-vl-120b-a12b"
            perceiver = MultimodalPerceiver(
                consent=VisionConsentPolicy(cloud_vision_allowed=False),
                cloud_adapter=cloud,
            )
            obs = perceiver.observe_image_file(img_path, use_cloud=True, explicit_user_consent=False)
            self.assertTrue(obs.ok)
            self.assertFalse(obs.cloud_used)
            cloud.describe_image.assert_not_called()
            self.assertTrue(any("blocked" in n.lower() for n in obs.notes))

            # Explicit per-call consent allows cloud adapter when VL model is configured.
            cloud.describe_image.return_value = (True, "Mock VL description", None)
            obs_ok = perceiver.observe_image_file(img_path, use_cloud=True, explicit_user_consent=True)
            self.assertTrue(obs_ok.cloud_used)
            cloud.describe_image.assert_called_once()

    @unittest.skipUnless(shutil.which("tesseract"), "tesseract not installed")
    def test_observe_screen_combines_ocr_and_atspi_and_cleans_up(self) -> None:
        captured_paths: list[Path] = []

        def _fake_shot(window=None, out=None):
            p = Path(out)
            captured_paths.append(p)
            _make_error_png(p, "DIALOG: Save changes?")
            return DesktopResult(ok=True, operation="screenshot", data={"path": str(p)})

        obs_mock = MagicMock()
        obs_mock.desktop.return_value = DesktopResult(ok=True, operation="desktop", data={"active_window": {"title": "Editor"}})
        obs_mock.ui.return_value = DesktopResult(ok=True, operation="ui", data={"controls": ["Save", "Cancel"]})
        obs_mock.screenshot.side_effect = _fake_shot

        ct = ConversationTracker()
        perceiver = MultimodalPerceiver(observer=obs_mock, conversation_tracker=ct)
        res = perceiver.observe_screen(include_accessibility=True)
        self.assertTrue(res.ok)
        self.assertIn("Save", res.accessibility_summary)
        self.assertIn("save", res.ocr_text.lower())
        # Temp screenshot directory MUST be deleted immediately after observation!
        self.assertTrue(captured_paths)
        self.assertFalse(captured_paths[0].exists())
        self.assertEqual(ct.snapshot()["last_window_title"], "Editor")


class TestCuePlayerInterruptionAndHud(unittest.TestCase):
    """Acceptance B, C, H, J: cue player serialization, interrupt keeps bg tasks, HUD snapshot."""

    def test_cue_player_chime_and_active_conversation_guard(self) -> None:
        pcm = generate_chime_pcm(sample_rate=22050, freq_hz=660.0, duration_ms=100)
        self.assertGreater(len(pcm), 4000)
        self.assertEqual(len(pcm) % 2, 0)

        busy = {"active": True}
        player = VoiceCuePlayer(is_conversation_active_fn=lambda: busy["active"])
        # Non-critical skipped while conversation is active
        self.assertFalse(player.play_alert("Info update", critical=False))
        # Disabled player plays nothing
        player.set_enabled(False)
        self.assertFalse(player.play_alert("Critical!", critical=True))

    def test_interrupt_preserves_unrelated_background_task_and_hud_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = RuntimeConfig(
                provider="mock",
                memory_db_path=Path(td) / "m.db",
                audit_db_path=Path(td) / "a.db",
                tasks_db_path=Path(td) / "t.db",
                schedules_db_path=Path(td) / "s.db",
                monitors_db_path=Path(td) / "mon.db",
                mcp_enabled=False,
            )
            orch = build_orchestrator(cfg, register_desktop=False, register_mcp=False, interactive_approval=False)
            for tname in ("vision_ocr_image", "vision_describe_image", "vision_observe_screen"):
                self.assertIn(tname, orch.registry)

            # Start a slow unrelated background task.
            gate = threading.Event()
            slow_provider = MockProvider([ModelResponse(content="bg done")])
            orig_gen = slow_provider.generate

            def _slow_gen(msgs, tools=None):
                gate.wait(timeout=3.0)
                return orig_gen(msgs, tools=tools)

            slow_provider.generate = _slow_gen  # type: ignore[method-assign]
            orch.task_runner.loop.provider = slow_provider
            bg_task = orch.task_runner.submit("Unrelated background research")

            emitted: list[tuple[str, dict]] = []
            bridge = HudBridgeService(
                orch,
                runtime_config=cfg,
                task_runner=orch.task_runner,
                conversation_tracker=orch.conversation_tracker,
                broadcast_fn=lambda mtype, payload: emitted.append((mtype, payload)),
            )
            resp = bridge.handle_message(parse_client_message('{"type":"interrupt"}'))
            self.assertTrue(resp["interrupted"])
            self.assertEqual(bridge.snapshot()["assistant_state"], "interrupted")
            self.assertEqual(bridge.snapshot()["vision_mode"], "local_only")
            self.assertTrue(bridge.snapshot()["voice_notifications_enabled"])
            # Unrelated background task must NOT be cancelled!
            self.assertNotEqual(orch.task_runner.get_task(bg_task.task_id).status, TaskStatus.CANCELLED)

            gate.set()
            orch.monitor_engine.stop()
            orch.scheduler.stop()
            orch.task_runner.shutdown(wait=True)
            orch.task_store.close()


if __name__ == "__main__":
    unittest.main()
