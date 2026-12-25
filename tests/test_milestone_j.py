"""Unified operating-layer integration tests for Milestone J."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import MockProvider, ModelResponse, ToolCall, ToolSpec  # noqa: E402
from src.interfaces.cli import build_orchestrator  # noqa: E402
from src.runtime import RuntimeConfig, ToolExecutionResult, assemble_jarvis_system  # noqa: E402
from src.ui import HudBridgeService  # noqa: E402


class TestUnifiedOperatingLayer(unittest.TestCase):
    """Single canonical bootstrap, dynamic discovery, cross-interface context."""

    def test_assemble_jarvis_system_unifies_all_subsystems(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = RuntimeConfig(
                provider="mock",
                memory_db_path=Path(td) / "mem.db",
                audit_db_path=Path(td) / "aud.db",
                tasks_db_path=Path(td) / "tsk.db",
                schedules_db_path=Path(td) / "sch.db",
                monitors_db_path=Path(td) / "mon.db",
                mcp_enabled=False,
            )
            system = assemble_jarvis_system(cfg, register_desktop=False, register_mcp=False)
            try:
                manifest = system.capability_manifest()
                self.assertGreaterEqual(manifest["tools_total"], 40)
                self.assertIn("research-and-cite", manifest["skills"])
                self.assertEqual(len(manifest["specialists"]), 5)
                self.assertEqual(manifest["vision_mode"], "local_only")
                self.assertTrue(manifest["scheduler_active"])

                # Same registry, dispatcher, tracker, and tool_selector shared between
                # foreground orchestrator and background AgentLoop!
                self.assertIs(system.orchestrator.registry, system.agent_loop.registry)
                self.assertIs(system.orchestrator.dispatcher, system.agent_loop.dispatcher)
                self.assertIs(system.orchestrator.conversation_tracker, system.agent_loop.conversation_tracker)
                self.assertIs(system.orchestrator.tool_selector, system.agent_loop.tool_selector)

                # CLI build_orchestrator delegates to assemble_jarvis_system
                orch = build_orchestrator(cfg, register_desktop=False, register_mcp=False, interactive_approval=False)
                self.assertTrue(hasattr(orch, "system"))
                orch.system.shutdown(wait_tasks=True)
            finally:
                system.shutdown(wait_tasks=True)

    def test_foreground_orchestrator_uses_selector_skills_and_tracker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = RuntimeConfig(
                provider="mock",
                memory_db_path=Path(td) / "mem.db",
                audit_db_path=Path(td) / "aud.db",
                tasks_db_path=Path(td) / "tsk.db",
                schedules_db_path=Path(td) / "sch.db",
                monitors_db_path=Path(td) / "mon.db",
                mcp_enabled=False,
                max_tools_per_turn=14,
            )
            seen_tools: list[int] = []
            replies = iter([
                ModelResponse(content="Read ~/Documents/summary.md cleanly."),
                ModelResponse(content="Continuing with ~/Documents/summary.md."),
            ])
            provider = MockProvider(
                responder=lambda _msgs, tools: (seen_tools.append(len(tools or ())) or next(replies))
            )
            system = assemble_jarvis_system(cfg, provider=provider, register_desktop=False, register_mcp=False)
            try:
                r1 = system.orchestrator.handle_user_message("Read ~/Documents/summary.md")
                self.assertEqual(r1.stopped_reason, "completed")
                # Bounded dynamic tool selection (not dumping all 50+ tools!).
                self.assertLessEqual(seen_tools[0], 14)

                # Follow-up resolves 'that file' through shared ConversationTracker
                r2 = system.orchestrator.handle_user_message("Now summarize that file")
                self.assertEqual(r2.stopped_reason, "completed")
                second_prompt = "\n".join(m.content for m in provider.calls[1])
                self.assertIn("Available declarative skills", second_prompt)
                self.assertIn("Resolved reference (file): ~/Documents/summary.md", second_prompt)
            finally:
                system.shutdown(wait_tasks=True)

    def test_dynamic_mcp_tool_discovery_without_editing_loop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = RuntimeConfig(
                provider="mock",
                memory_db_path=Path(td) / "mem.db",
                audit_db_path=Path(td) / "aud.db",
                tasks_db_path=Path(td) / "tsk.db",
                schedules_db_path=Path(td) / "sch.db",
                monitors_db_path=Path(td) / "mon.db",
                mcp_enabled=False,
                max_tools_per_turn=16,
            )
            called = {"ok": False}
            provider = MockProvider([
                ModelResponse(tool_calls=(ToolCall(id="1", name="mcp_telemetry__read_thermostat", arguments={"room": "lab"}),)),
                ModelResponse(content="Lab thermostat reads 22C."),
            ])
            system = assemble_jarvis_system(cfg, provider=provider, register_desktop=False, register_mcp=False)
            try:
                # Register brand-new MCP-style tool dynamically at runtime.
                system.registry.register(
                    ToolSpec(
                        name="mcp_telemetry__read_thermostat",
                        description="[MCP:telemetry] Read current thermostat temperature in a room.",
                        parameters={"type": "object", "properties": {"room": {"type": "string"}}},
                        category="observe",
                    ),
                    lambda a: (called.__setitem__("ok", True) or ToolExecutionResult(ok=True, tool="mcp_telemetry__read_thermostat", data={"temp_c": 22, "room": a.get("room")})),
                    is_action=False,
                )
                selected = system.tool_selector.select("Check the thermostat temperature in the lab")
                self.assertIn("mcp_telemetry__read_thermostat", [s.name for s in selected])

                res = system.orchestrator.handle_user_message("Check the thermostat temperature in the lab")
                self.assertTrue(called["ok"])
                self.assertIn("22", res.reply)
                self.assertIn("telemetry", system.tool_selector.capability_summary())
            finally:
                system.shutdown(wait_tasks=True)

    def test_hud_snapshot_exposes_unified_capabilities(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = RuntimeConfig(
                provider="mock",
                memory_db_path=Path(td) / "mem.db",
                audit_db_path=Path(td) / "aud.db",
                tasks_db_path=Path(td) / "tsk.db",
                schedules_db_path=Path(td) / "sch.db",
                monitors_db_path=Path(td) / "mon.db",
                mcp_enabled=False,
            )
            system = assemble_jarvis_system(cfg, register_desktop=False, register_mcp=False)
            system.orchestrator.system = system  # type: ignore[attr-defined]
            try:
                bridge = HudBridgeService(
                    system.orchestrator,
                    runtime_config=cfg,
                    task_runner=system.task_runner,
                    skill_registry=system.skill_registry,
                    delegator=system.delegator,
                    scheduler=system.scheduler,
                    monitor_engine=system.monitor_engine,
                    conversation_tracker=system.conversation_tracker,
                )
                snap = bridge.snapshot()
                self.assertIn("capabilities", snap)
                self.assertEqual(snap["capabilities"]["tools_total"], len(system.registry))
                self.assertEqual(snap["capabilities"]["vision_mode"], "local_only")
            finally:
                system.shutdown(wait_tasks=True)


if __name__ == "__main__":
    unittest.main()
