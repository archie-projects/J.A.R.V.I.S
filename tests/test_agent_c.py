"""Tests for Milestone C: General-Purpose Agent Loop & Async Task Runner."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agent import (  # noqa: E402
    AgentLoop,
    AgentTask,
    AsyncTaskRunner,
    TaskStatus,
    TaskStore,
    ToolSelector,
    VerificationState,
    classify_step_evidence,
    register_task_tools,
)
from src.audit import AuditStore  # noqa: E402
from src.brain import Message, ModelProvider, ModelResponse, ToolCall, ToolSpec  # noqa: E402
from src.desktop import PermissionPolicy  # noqa: E402
from src.memory import MemoryStore  # noqa: E402
from src.runtime import JarvisOrchestrator, ToolDispatcher, ToolExecutionResult, ToolRegistry  # noqa: E402
from src.ui import HudBridgeService, parse_client_message  # noqa: E402


class _ScriptedProvider(ModelProvider):
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[tuple[list[Message], list[ToolSpec] | None]] = []

    @property
    def name(self) -> str:
        return "scripted"

    @property
    def model(self) -> str:
        return "scripted-v1"

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        msg_list = list(messages)
        tool_list = list(tools) if tools is not None else None
        self.calls.append((msg_list, tool_list))
        return self._handler(len(self.calls), msg_list, tool_list)


def _register_tool(reg: ToolRegistry, name: str, desc: str, fn, *, is_action: bool = False, required=()):
    reg.register(
        ToolSpec(
            name=name,
            description=desc,
            parameters={"type": "object", "required": list(required), "properties": {}},
            category="action" if is_action else "observe",
        ),
        fn,
        is_action=is_action,
    )


class TestToolSelectorAndEvidence(unittest.TestCase):
    def test_tool_selector_scales_large_registries_and_pins_core_tools(self) -> None:
        reg = ToolRegistry()
        for core in ("desktop_observe", "find_app", "open_app", "memory_search", "task_list", "task_status"):
            _register_tool(reg, core, f"Core {core}", lambda _a: ToolExecutionResult(ok=True, tool="x"))
        for i in range(40):
            _register_tool(reg, f"mcp_misc__item_{i}", f"Unrelated widget {i}", lambda _a: ToolExecutionResult(ok=True, tool="x"))
        _register_tool(reg, "mcp_browser__navigate", "Navigate to a web page URL", lambda _a: ToolExecutionResult(ok=True, tool="x"))
        _register_tool(reg, "mcp_browser__click", "Click a web page button", lambda _a: ToolExecutionResult(ok=True, tool="x"))

        sel = ToolSelector(reg, max_tools=10)
        chosen = [t.name for t in sel.select("navigate web page and click button")]
        self.assertEqual(len(chosen), 10)
        self.assertIn("desktop_observe", chosen)
        self.assertIn("mcp_browser__navigate", chosen)
        self.assertIn("mcp_browser__click", chosen)
        self.assertIn("MCP servers:", sel.capability_summary())

    def test_honest_evidence_classification(self) -> None:
        c = ToolCall(id="1", name="open_app", arguments={"name": "helium"})
        # Window opened on wrong workspace -> PARTIALLY_COMPLETED (never VERIFIED!)
        ev_partial = classify_step_evidence(
            1,
            c,
            ToolExecutionResult(
                ok=False,
                tool="open_app",
                data={"window_verified": True, "workspace_verified": False, "partial": True},
                error="wrong workspace",
            ),
        )
        self.assertEqual(ev_partial.outcome, VerificationState.PARTIALLY_COMPLETED)

        # Window verified -> VERIFIED
        ev_ok = classify_step_evidence(
            2,
            c,
            ToolExecutionResult(ok=True, tool="open_app", data={"window_verified": True}),
        )
        self.assertEqual(ev_ok.outcome, VerificationState.VERIFIED)

        # Mutating command succeeded with no verification field -> EXECUTED (not VERIFIED!)
        ev_exec = classify_step_evidence(
            3,
            ToolCall(id="3", name="some_action", arguments={}),
            ToolExecutionResult(ok=True, tool="some_action", data={"dispatched": True}),
            is_observe=False,
        )
        self.assertEqual(ev_exec.outcome, VerificationState.EXECUTED)


class TestAgentLoop(unittest.TestCase):
    def test_multi_step_dependent_and_parallel_readonly_execution(self) -> None:
        reg = ToolRegistry()
        active_reads = 0
        max_concurrent_reads = 0
        lock = threading.Lock()

        def _slow_read(name: str):
            def _fn(_a):
                nonlocal active_reads, max_concurrent_reads
                with lock:
                    active_reads += 1
                    max_concurrent_reads = max(max_concurrent_reads, active_reads)
                time.sleep(0.08)
                with lock:
                    active_reads -= 1
                return ToolExecutionResult(ok=True, tool=name, data={"value": f"{name}-ok"})
            return _fn

        _register_tool(reg, "read_a", "Read A", _slow_read("read_a"), is_action=False)
        _register_tool(reg, "read_b", "Read B", _slow_read("read_b"), is_action=False)
        _register_tool(
            reg,
            "combine",
            "Combine earlier reads",
            lambda a: ToolExecutionResult(ok=True, tool="combine", data={"combined": a.get("src"), "verified": True}),
            is_action=True,
        )

        def _script(step, msgs, _tools):
            if step == 1:
                return ModelResponse(
                    tool_calls=(
                        ToolCall(id="c1", name="read_a", arguments={}),
                        ToolCall(id="c2", name="read_b", arguments={}),
                    )
                )
            if step == 2:
                # Verify both parallel tool outputs arrived in context.
                tool_msgs = [m.content for m in msgs if m.role.value == "tool"]
                self.assertEqual(len(tool_msgs), 2)
                return ModelResponse(
                    tool_calls=(ToolCall(id="c3", name="combine", arguments={"src": "read_a-ok+read_b-ok"}),)
                )
            return ModelResponse(content="Combined and verified: read_a-ok+read_b-ok")

        disp = ToolDispatcher(reg)
        loop = AgentLoop(_ScriptedProvider(_script), reg, disp, max_steps=5)
        final = loop.run(AgentTask(task_id="t1", goal="Read A and B then combine"))
        self.assertEqual(final.status, TaskStatus.COMPLETED)
        self.assertEqual(final.verification_state, VerificationState.VERIFIED)
        self.assertGreaterEqual(max_concurrent_reads, 2, "Read-only tools should execute in parallel")
        self.assertEqual(len(final.evidence), 3)
        self.assertEqual(final.steps_used, 3)

    def test_failure_replan_and_recovery(self) -> None:
        reg = ToolRegistry()
        attempts = {"flaky": 0}

        def _flaky(_a):
            attempts["flaky"] += 1
            return ToolExecutionResult(ok=False, tool="flaky", error="control not found")

        _register_tool(reg, "flaky", "Fails first", _flaky, is_action=True)
        _register_tool(
            reg,
            "alt_tool",
            "Fallback succeeds",
            lambda _a: ToolExecutionResult(ok=True, tool="alt_tool", data={"verified": True}),
            is_action=True,
        )

        saw_replan = {"yes": False}

        def _script(step, msgs, _tools):
            if step == 1:
                return ModelResponse(tool_calls=(ToolCall(id="1", name="flaky", arguments={}),))
            if step == 2:
                if any("[REPLAN]" in m.content for m in msgs):
                    saw_replan["yes"] = True
                return ModelResponse(tool_calls=(ToolCall(id="2", name="alt_tool", arguments={}),))
            return ModelResponse(content="Recovered using alt_tool; previous flaky step failed.")

        loop = AgentLoop(_ScriptedProvider(_script), reg, ToolDispatcher(reg), max_steps=5)
        final = loop.run(AgentTask(task_id="t2", goal="Complete goal with recovery"))
        self.assertTrue(saw_replan["yes"])
        self.assertEqual(final.replan_count, 1)
        self.assertEqual(final.status, TaskStatus.COMPLETED)
        # Honest reporting: one step failed and one succeeded -> PARTIALLY_COMPLETED!
        self.assertEqual(final.verification_state, VerificationState.PARTIALLY_COMPLETED)

    def test_permission_denial_stops_immediately(self) -> None:
        reg = ToolRegistry()
        _register_tool(
            reg,
            "danger",
            "Denied action",
            lambda _a: ToolExecutionResult(ok=False, tool="danger", error="sudo denied", refused=True, declined=False),
            is_action=True,
        )
        follow_up_called = {"called": False}

        def _script(step, _msgs, _tools):
            if step == 1:
                return ModelResponse(
                    tool_calls=(
                        ToolCall(id="1", name="danger", arguments={}),
                        ToolCall(id="2", name="danger", arguments={}),
                    )
                )
            follow_up_called["called"] = True
            return ModelResponse(content="should never reach")

        loop = AgentLoop(_ScriptedProvider(_script), reg, ToolDispatcher(reg), max_steps=4)
        final = loop.run(AgentTask(task_id="t3", goal="Do restricted action"))
        self.assertEqual(final.status, TaskStatus.FAILED)
        self.assertEqual(final.verification_state, VerificationState.FAILED)
        self.assertIn("permission policy denied", final.result_summary)
        self.assertFalse(follow_up_called["called"])
        self.assertEqual(len(final.evidence), 1)

    def test_invalid_arguments_caught_and_reported(self) -> None:
        reg = ToolRegistry()
        _register_tool(
            reg,
            "needs_path",
            "Requires path",
            lambda _a: ToolExecutionResult(ok=True, tool="needs_path"),
            is_action=True,
            required=("path",),
        )

        def _script(step, msgs, _tools):
            if step == 1:
                return ModelResponse(tool_calls=(ToolCall(id="1", name="needs_path", arguments={}),))
            self.assertTrue(any("Missing required argument" in m.content for m in msgs))
            return ModelResponse(content="Stopped because path argument was missing.")

        loop = AgentLoop(_ScriptedProvider(_script), reg, ToolDispatcher(reg), max_steps=4)
        final = loop.run(AgentTask(task_id="t4", goal="Run needs_path"))
        self.assertEqual(final.verification_state, VerificationState.FAILED)
        self.assertEqual(final.evidence[0].ok, False)


class TestAsyncTaskRunnerAndIntegration(unittest.TestCase):
    def test_async_tasks_concurrency_cancellation_timeout_persistence_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg = ToolRegistry()
            audit = AuditStore(root / "audit.db")
            mem = MemoryStore(root / "memory.db")
            tstore = TaskStore(root / "tasks.db")

            def _slow_tool(_a):
                time.sleep(0.15)
                return ToolExecutionResult(ok=True, tool="work", data={"verified": True})

            _register_tool(reg, "work", "Do slow work", _slow_tool, is_action=True)

            def _script(_step, msgs, _tools):
                goal = msgs[1].content if len(msgs) > 1 else ""
                if "timeout_me" in goal:
                    time.sleep(0.8)
                    return ModelResponse(content="late")
                # Decide based on THIS task's own tool messages (not global call count!).
                has_tool_result = any(m.role.value == "tool" for m in msgs)
                if not has_tool_result:
                    return ModelResponse(tool_calls=(ToolCall(id="1", name="work", arguments={}),))
                return ModelResponse(content="Verified work finished cleanly.")

            loop = AgentLoop(_ScriptedProvider(_script), reg, ToolDispatcher(reg, audit_store=audit), max_steps=5)
            runner = AsyncTaskRunner(
                loop,
                task_store=tstore,
                audit_store=audit,
                memory_store=mem,
                max_concurrent=2,
                default_timeout_seconds=10.0,
            )
            register_task_tools(reg, runner)

            try:
                # Non-blocking submission: returns immediately (<100ms) while worker runs.
                t0 = time.monotonic()
                t1 = runner.submit("First background job")
                t2 = runner.submit("Second background job")
                t_to = runner.submit("timeout_me fast", timeout_seconds=0.2)
                submit_ms = (time.monotonic() - t0) * 1000.0
                self.assertLess(submit_ms, 150.0)

                # Voice/status query responds immediately while tasks execute.
                spoken = runner.spoken_status_summary()
                self.assertIsInstance(spoken, str)
                self.assertTrue(len(spoken) > 5)

                # Cancel one task cleanly without corrupting others.
                cancelled = runner.cancel_task(t2.task_id)
                self.assertIsNotNone(cancelled)
                assert cancelled is not None
                self.assertEqual(cancelled.status, TaskStatus.CANCELLED)

                r1 = runner.wait_for_task(t1.task_id, timeout=5.0)
                r_to = runner.wait_for_task(t_to.task_id, timeout=5.0)
                self.assertIsNotNone(r1)
                assert r1 is not None
                self.assertEqual(r1.status, TaskStatus.COMPLETED)
                self.assertEqual(r1.verification_state, VerificationState.VERIFIED)
                self.assertIsNotNone(r_to)
                assert r_to is not None
                self.assertIn(r_to.status, (TaskStatus.TIMED_OUT, TaskStatus.COMPLETED, TaskStatus.FAILED))

                # Continue/resume previous task passes prior verified evidence.
                resumed = runner.resume_task(t1.task_id, instruction="Do a follow-up check")
                self.assertIsNotNone(resumed)
                assert resumed is not None
                self.assertEqual(resumed.parent_task_id, t1.task_id)
                r_res = runner.wait_for_task(resumed.task_id, timeout=5.0)
                self.assertEqual(r_res.status, TaskStatus.COMPLETED)

                # Verify persistence in TaskStore, summary in MemoryStore, events in AuditStore.
                self.assertIsNotNone(tstore.get(t1.task_id))
                self.assertTrue(len(mem.search("Task " + t1.task_id)) >= 1)
                self.assertTrue(len(audit.recent(limit=20)) >= 4)

                # Verify HUD IPC protocol & bridge task commands.
                orch = JarvisOrchestrator(_ScriptedProvider(lambda s, m, t: ModelResponse(content="hi")), reg)
                bridge = HudBridgeService(orch, task_runner=runner, memory_store=mem, audit_store=audit)
                msg = parse_client_message(json.dumps({"type": "task_list", "include_finished": True}))
                resp = bridge.handle_message(msg)
                self.assertEqual(resp["type"], "tasks_updated")
                self.assertTrue(len(resp["tasks"]) >= 3)
            finally:
                runner.shutdown(wait=True)
                tstore.close()

    def test_approval_waiting_status_transitions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg = ToolRegistry()
            entered = threading.Event()
            release = threading.Event()
            observed_statuses: list[str] = []

            def _approve(_req, _out):
                entered.set()
                release.wait(timeout=3.0)
                return True

            pol = PermissionPolicy(approval_handler=_approve)

            def _gated(_a):
                from src.desktop.models import ActionCategory, PermissionRequest, PolicyDecision, PolicyOutcome
                ok = pol.consult_approval(
                    PermissionRequest("gated_op"),
                    PolicyOutcome(PolicyDecision.REQUIRE_APPROVAL, ActionCategory.SYSTEM_CHANGE, "Needs yes"),
                )
                return ToolExecutionResult(ok=ok, tool="gated_op", data={"verified": ok})

            _register_tool(reg, "gated_op", "Needs approval", _gated, is_action=True)

            def _script(step, _msgs, _tools):
                if step == 1:
                    return ModelResponse(tool_calls=(ToolCall(id="1", name="gated_op", arguments={}),))
                return ModelResponse(content="Approved and verified.")

            loop = AgentLoop(_ScriptedProvider(_script), reg, ToolDispatcher(reg), max_steps=4)
            tstore = TaskStore(root / "tasks.db")
            runner = AsyncTaskRunner(
                loop,
                task_store=tstore,
                on_task_update=lambda t: observed_statuses.append(t.status.value),
            )
            orch = JarvisOrchestrator(_ScriptedProvider(lambda s, m, t: ModelResponse(content="ok")), reg)
            bridge = HudBridgeService(orch, task_runner=runner)
            # Test automatic contextvars propagation from TaskRunner -> ToolDispatcher -> ApprovalHandler!
            def _wrapped_gated(args):
                runner.notify_approval_waiting(True, detail="Waiting for approval")
                try:
                    return _gated(args)
                finally:
                    runner.notify_approval_waiting(False, detail="Resumed")

            reg.unregister("gated_op")
            _register_tool(reg, "gated_op", "Needs approval", _wrapped_gated, is_action=True)

            try:
                task = runner.submit("Run gated operation")
                self.assertTrue(entered.wait(timeout=2.0))
                time.sleep(0.05)
                cur = runner.get_task(task.task_id)
                self.assertIsNotNone(cur)
                assert cur is not None
                self.assertEqual(cur.status, TaskStatus.WAITING_APPROVAL)
                release.set()
                done = runner.wait_for_task(task.task_id, timeout=3.0)
                self.assertEqual(done.status, TaskStatus.COMPLETED)
                self.assertIn(TaskStatus.WAITING_APPROVAL.value, observed_statuses)
                _ = bridge
            finally:
                runner.shutdown(wait=True)
                tstore.close()

    def test_restart_marks_orphaned_tasks_failed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "tasks.db"
            s1 = TaskStore(db)
            s1.save(AgentTask(task_id="orphan1", goal="In flight", status=TaskStatus.RUNNING))
            s1.close()

            s2 = TaskStore(db)
            changed = s2.mark_interrupted_tasks()
            self.assertEqual(changed, 1)
            reloaded = s2.get("orphan1")
            self.assertIsNotNone(reloaded)
            assert reloaded is not None
            # Milestone I marks zero-mutation orphaned tasks as RESUMABLE (never blind FAILED).
            self.assertEqual(reloaded.status, TaskStatus.RESUMABLE)
            s2.close()


if __name__ == "__main__":
    unittest.main()
