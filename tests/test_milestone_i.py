"""Failure-injection, restart-recovery, idempotency, and resilience tests for Milestone I."""

from __future__ import annotations

import json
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

from src.agent import (  # noqa: E402
    AgentLoop,
    AgentTask,
    AsyncTaskRunner,
    CircuitBreaker,
    TaskStatus,
    TaskStore,
    classify_failure,
    make_action_idempotency_key,
)
from src.brain import MockProvider, ModelResponse, ProviderError, ProviderRouter, ToolCall, ToolSpec  # noqa: E402
from src.exec.sandbox import build_bwrap_argv, detect_bwrap, probe_bwrap_sandbox  # noqa: E402
from src.mcp import McpClientHub, McpServerConfig, McpToolInfo, McpToolResult  # noqa: E402
from src.runtime import ToolDispatcher, ToolExecutionResult, ToolRegistry  # noqa: E402
from src.ui import HudBridgeService, parse_client_message  # noqa: E402


class TestDurableCheckpointsAndIdempotency(unittest.TestCase):
    """Restart recovery, RESUMABLE vs INTERRUPTED, pause/resume/retry, idempotency."""

    def test_restart_distinguishes_resumable_vs_uncertain_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "tasks.db"
            s1 = TaskStore(db)
            s1.save(AgentTask(task_id="ro-1", goal="Read-only research", status=TaskStatus.RUNNING))
            s1.save(
                AgentTask(
                    task_id="mut-1",
                    goal="Edit project file",
                    status=TaskStatus.RUNNING,
                    executed_mutation_keys=("fs_write_text:deadbeef1234",),
                )
            )
            s1.close()

            # Simulate restart
            s2 = TaskStore(db)
            changed = s2.mark_interrupted_tasks()
            self.assertEqual(changed, 2)
            self.assertEqual(s2.get("ro-1").status, TaskStatus.RESUMABLE)
            self.assertEqual(s2.get("mut-1").status, TaskStatus.INTERRUPTED)
            self.assertTrue(s2.get("mut-1").brief()["has_uncertain_mutation"])
            s2.close()

    def test_idempotency_prevents_blind_replay_on_resume_and_retry(self) -> None:
        calls = {"writes": 0}
        reg = ToolRegistry()
        reg.register(
            ToolSpec(name="write_item", description="mutating write", parameters={"type": "object"}, category="action"),
            lambda a: (calls.__setitem__("writes", calls["writes"] + 1) or ToolExecutionResult(ok=True, tool="write_item", data={"ok": True})),
            is_action=True,
        )
        idem_key = make_action_idempotency_key("write_item", {"id": 42})

        # Model attempts to replay the already-executed mutation -> idempotency guard blocks it!
        provider = MockProvider([
            ModelResponse(tool_calls=(ToolCall(id="1", name="write_item", arguments={"id": 42}),)),
            ModelResponse(content="Verified state without replaying write."),
        ])
        loop = AgentLoop(provider, reg, ToolDispatcher(reg))
        final = loop.run(
            AgentTask(task_id="res-1", goal="Resume write job"),
            skip_mutation_keys=frozenset({idem_key}),
        )
        self.assertEqual(calls["writes"], 0)
        self.assertTrue(any("idempotency_skip:write_item" in e for e in final.recovery_events))

    def test_pause_event_checkpoints_cleanly(self) -> None:
        reg = ToolRegistry()
        reg.register(
            ToolSpec(name="obs", description="read", parameters={"type": "object"}, category="observe"),
            lambda _a: ToolExecutionResult(ok=True, tool="obs", data={"v": 1}),
            is_action=False,
        )
        pause_ev = threading.Event()
        pause_ev.set()
        provider = MockProvider([ModelResponse(content="should not run")])
        loop = AgentLoop(provider, reg, ToolDispatcher(reg))
        final = loop.run(AgentTask(task_id="p1", goal="Long task"), pause_event=pause_ev)
        self.assertEqual(final.status, TaskStatus.PAUSED)
        self.assertIn("paused_at_step:0", final.recovery_events)
        self.assertIsNone(final.finished_at)


class TestStagnationDeclineAndBudgets(unittest.TestCase):
    """Stagnation detection, stale-ref recovery, terminal decline, tool-call budget."""

    def test_stagnation_detected_instead_of_looping(self) -> None:
        reg = ToolRegistry()
        reg.register(
            ToolSpec(name="flaky_obs", description="always same error", parameters={"type": "object"}, category="observe"),
            lambda _a: ToolExecutionResult(ok=False, tool="flaky_obs", error="window not found"),
            is_action=False,
        )
        provider = MockProvider([
            ModelResponse(tool_calls=(ToolCall(id=str(i), name="flaky_obs", arguments={}),))
            for i in range(6)
        ])
        loop = AgentLoop(provider, reg, ToolDispatcher(reg), max_steps=6, max_replans=5)
        final = loop.run(AgentTask(task_id="stag-1", goal="Find missing window"))
        self.assertEqual(final.status, TaskStatus.BLOCKED)
        self.assertEqual(final.error, "stagnation_detected")
        self.assertEqual(final.steps_used, 3)
        self.assertTrue(any("stagnation_detected" in r for r in final.recovery_events))

    def test_tool_call_budget_stops_runaway_agent(self) -> None:
        reg = ToolRegistry()
        n = {"c": 0}
        reg.register(
            ToolSpec(name="obs", description="read", parameters={"type": "object"}, category="observe"),
            lambda _a: (n.__setitem__("c", n["c"] + 1) or ToolExecutionResult(ok=True, tool="obs", data={"n": n["c"]})),
            is_action=False,
        )
        provider = MockProvider([
            ModelResponse(tool_calls=(ToolCall(id=str(i), name="obs", arguments={"i": i}),))
            for i in range(5)
        ])
        loop = AgentLoop(provider, reg, ToolDispatcher(reg), max_steps=10, max_tool_calls=2)
        final = loop.run(AgentTask(task_id="bud-1", goal="Loop reads"))
        self.assertEqual(final.status, TaskStatus.BLOCKED)
        self.assertEqual(final.error, "tool_call_budget_exceeded")
        self.assertEqual(final.budget["tool_calls_used"], 2)

    def test_approval_denial_remains_terminal_for_denied_action(self) -> None:
        calls = {"n": 0}
        reg = ToolRegistry()

        def _gated(_a):
            calls["n"] += 1
            return ToolExecutionResult(ok=False, tool="danger_op", error="User declined.", refused=True, declined=True)

        reg.register(
            ToolSpec(name="danger_op", description="gated", parameters={"type": "object"}, category="action"),
            _gated,
            is_action=True,
        )
        provider = MockProvider([
            ModelResponse(tool_calls=(ToolCall(id="1", name="danger_op", arguments={"x": 1}),)),
            ModelResponse(tool_calls=(ToolCall(id="2", name="danger_op", arguments={"x": 1}),)),
            ModelResponse(content="Stopped because user declined danger_op."),
        ])
        loop = AgentLoop(provider, reg, ToolDispatcher(reg))
        final = loop.run(AgentTask(task_id="dec-1", goal="Try gated op"))
        # Underlying handler was invoked ONLY ONCE; second attempt blocked as terminal decline!
        self.assertEqual(calls["n"], 1)
        self.assertTrue(any("terminal_decline:danger_op" in r for r in final.recovery_events))

    def test_classify_failure_categories(self) -> None:
        self.assertEqual(classify_failure("HTTP 429 rate limit exceeded"), "rate_limit")
        self.assertEqual(classify_failure("Request timed out"), "timeout")
        self.assertEqual(classify_failure("Element not found (stale ref)"), "stale_ref")
        self.assertEqual(classify_failure("Broken pipe"), "crash")
        self.assertEqual(classify_failure("401 unauthorized"), "permanent")
        self.assertEqual(classify_failure("503 service unavailable"), "transient")


class TestProviderResilienceAndMcpCrash(unittest.TestCase):
    """Circuit breaker, vision-preserving fallback, MCP crash recovery."""

    def test_provider_circuit_breaker_and_no_silent_vision_downgrade(self) -> None:
        primary = MagicMock()
        primary.name = "cloud_vl"
        primary.model = "nvidia/nemotron-3.5-super-vl-120b-a12b"
        primary.generate.side_effect = ProviderError("503 down", provider="cloud_vl", unavailable=True)

        fallback_text = MagicMock()
        fallback_text.name = "local_text"
        fallback_text.model = "qwen2.5:7b"
        fallback_text.generate.return_value = ModelResponse(content="text reply", provider="local_text", model="qwen2.5:7b")

        router = ProviderRouter(primary, fallback_text, failure_threshold=2, reset_timeout_seconds=60.0)

        # Vision request MUST NOT silently downgrade to text-only fallback!
        with self.assertRaises(ProviderError) as ctx:
            router.generate([], require_vision=True)
        self.assertIn("downgrade", str(ctx.exception).lower())
        fallback_text.generate.assert_not_called()

        # Second text failure opens circuit breaker -> subsequent call skips primary cleanly!
        res = router.generate([])
        self.assertEqual(res.content, "text reply")
        self.assertEqual(router.health()["primary"]["state"], "open")
        self.assertEqual(primary.generate.call_count, 2)
        res2 = router.generate([])
        self.assertEqual(res2.content, "text reply")
        self.assertEqual(primary.generate.call_count, 2)

    def test_mcp_crash_restarts_readonly_but_refuses_mutating_replay(self) -> None:
        new_client = MagicMock()
        new_client.is_running = True
        new_client.list_tools.return_value = [
            McpToolInfo(server="srv", name="read_x", qualified_name="mcp_srv__read_x", description="ro", input_schema={"type": "object"}, annotations={"readOnlyHint": True}),
            McpToolInfo(server="srv", name="write_x", qualified_name="mcp_srv__write_x", description="rw", input_schema={"type": "object"}, annotations={"readOnlyHint": False}),
        ]
        new_client.call_tool.return_value = McpToolResult(ok=True, server="srv", tool="read_x", content_text="recovered")

        from src.desktop import PermissionPolicy

        cfg = McpServerConfig(name="srv", command=("fake",), enabled=True, read_only_tools=frozenset({"read_x"}))
        hub = McpClientHub(
            [cfg],
            policy=PermissionPolicy(approval_handler=lambda _r, _o: True),
            client_factory=lambda _c: new_client,
        )
        hub.start_server("srv")
        reg = ToolRegistry()
        hub.register_into(reg)

        # Simulate crash on mutating tool -> refuses automatic restart+replay!
        new_client.is_running = False
        rw_res = reg.get("mcp_srv__write_x").handler({})
        self.assertFalse(rw_res.ok)
        self.assertIn("non-read-only", str(rw_res.error).lower())

        # Read-only tool triggers automatic restart cleanly!
        restarted = MagicMock()
        restarted.is_running = True
        restarted.list_tools.return_value = new_client.list_tools.return_value
        restarted.call_tool.return_value = McpToolResult(ok=True, server="srv", tool="read_x", content_text="restarted_ok")
        hub._client_factory = lambda _c: restarted
        ro_res = reg.get("mcp_srv__read_x").handler({})
        self.assertTrue(ro_res.ok)
        restarted.call_tool.assert_called_once()


class TestSandboxAndHudInspector(unittest.TestCase):
    """Bubblewrap probe helper + HUD task pause/retry/provider_health IPC."""

    def test_bwrap_helper_builds_restrictive_argv(self) -> None:
        info = detect_bwrap()
        self.assertIn("available", info)
        if info["available"]:
            argv = build_bwrap_argv(["/bin/true"], workspace=Path("/tmp"), writable_workspace=False, allow_network=False)
            self.assertIn("--unshare-net", argv)
            self.assertIn("--unshare-pid", argv)
            self.assertIn("--die-with-parent", argv)
            self.assertIn("--ro-bind", argv)
            probe = probe_bwrap_sandbox("/tmp")
            self.assertIn("functional", probe)

    def test_hud_ipc_pause_retry_and_provider_health(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(Path(td) / "tasks.db")
            reg = ToolRegistry()
            loop = AgentLoop(MockProvider([ModelResponse(content="done")]), reg, ToolDispatcher(reg))
            runner = AsyncTaskRunner(loop, task_store=store)
            orch = MagicMock()
            orch.provider = ProviderRouter(MockProvider([ModelResponse(content="hi")]))
            orch.registry = reg
            orch.memory_store = None
            orch.dispatcher = MagicMock()
            orch.dispatcher.audit_store = None

            t = runner.submit("Test inspector task")
            runner.wait_for_task(t.task_id, timeout=5.0)
            bridge = HudBridgeService(orch, task_runner=runner)
            snap = bridge.snapshot()
            self.assertIn("provider_health", snap)
            self.assertEqual(snap["provider_health"]["primary"]["state"], "closed")

            r_msg = bridge.handle_message(parse_client_message(json.dumps({"type": "task_retry", "task_id": t.task_id})))
            self.assertEqual(r_msg["type"], "task_started")
            runner.wait_for_task(r_msg["task"]["task_id"], timeout=5.0)
            runner.shutdown(wait=True)
            store.close()


if __name__ == "__main__":
    unittest.main()
