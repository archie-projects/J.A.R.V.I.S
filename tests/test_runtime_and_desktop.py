"""Tests for RuntimeConfig, ToolRegistry, ToolDispatcher, desktop tools, approvals, and orchestrator."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import MockProvider, ModelResponse, ProviderError, ToolCall, ToolSpec  # noqa: E402
from src.desktop import DesktopActions, DesktopObserver, DesktopResult, PermissionPolicy  # noqa: E402
from src.runtime import (  # noqa: E402
    APPROVAL_PROMPT,
    JarvisOrchestrator,
    RuntimeConfig,
    ToolDispatcher,
    ToolExecutionResult,
    ToolRegistry,
    build_provider,
    make_terminal_approval_handler,
    register_desktop_tools,
)
from src.desktop.models import ActionCategory, PermissionRequest, PolicyDecision, PolicyOutcome  # noqa: E402


class TestRuntimeConfig(unittest.TestCase):
    def test_dotenv_loading_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text(
                "# comment\n"
                "JARVIS_PROVIDER=openrouter\n"
                "JARVIS_CLOUD_API_KEY='sk-super-secret-value'\n"
                "JARVIS_LOCAL_ENABLED=true\n"
                "JARVIS_MAX_TOOL_STEPS=5\n",
                encoding="utf-8",
            )
            cfg = RuntimeConfig.from_env(
                env={"JARVIS_PROVIDER": "mock"},
                env_file=env_path,
            )
            # Explicit env overrides .env.
            self.assertEqual(cfg.provider, "mock")
            self.assertEqual(cfg.cloud_api_key, "sk-super-secret-value")
            self.assertTrue(cfg.local_enabled)
            self.assertEqual(cfg.max_tool_steps, 5)

            safe = cfg.safe_dict()
            self.assertEqual(safe["cloud_api_key"], "<set>")
            self.assertNotIn("sk-super-secret-value", json.dumps(safe))

    def test_build_provider_variants_and_invalid(self) -> None:
        self.assertEqual(build_provider(RuntimeConfig(provider="mock")).name, "mock")
        self.assertEqual(
            build_provider(RuntimeConfig(provider="ollama", local_model="m")).name,
            "local_ollama",
        )
        self.assertEqual(
            build_provider(RuntimeConfig(provider="llamacpp", local_model="m")).name,
            "local_openai",
        )
        with self.assertRaises(ValueError):
            build_provider(RuntimeConfig(provider="nonexistent_provider"))


class TestRegistryAndDispatcher(unittest.TestCase):
    def test_registry_separation_and_duplicate_rejection(self) -> None:
        reg = ToolRegistry()
        spec = ToolSpec(name="ping", description="desc", category="observe")
        reg.register(spec, lambda _a: ToolExecutionResult(True, "ping", "pong"), is_action=False)
        self.assertIn("ping", reg.observe_names())
        self.assertEqual(reg.action_names(), [])
        with self.assertRaises(ValueError):
            reg.register(spec, lambda _a: ToolExecutionResult(True, "ping"))

    def test_unknown_tool_rejected(self) -> None:
        reg = ToolRegistry()
        disp = ToolDispatcher(reg)
        res = disp.dispatch(ToolCall(id="1", name="shell_exec", arguments={"cmd": "rm -rf /"}))
        self.assertFalse(res.ok)
        self.assertTrue(res.refused)
        self.assertIn("Unknown", res.error or "")

    def test_missing_required_arg_rejected(self) -> None:
        reg = ToolRegistry()
        reg.register(
            ToolSpec(name="greet", description="d", parameters={"type": "object", "required": ["who"], "properties": {}}),
            lambda a: ToolExecutionResult(True, "greet", a["who"]),
        )
        disp = ToolDispatcher(reg)
        res = disp.dispatch(ToolCall(id="1", name="greet", arguments={}))
        self.assertFalse(res.ok)
        self.assertIn("who", res.error or "")

    def test_tool_timeout_and_exception_handling(self) -> None:
        reg = ToolRegistry()
        reg.register(
            ToolSpec(name="slow", description="d"),
            lambda _a: (time.sleep(1.5), ToolExecutionResult(True, "slow"))[1],
        )
        reg.register(
            ToolSpec(name="boom", description="d"),
            lambda _a: (_ for _ in ()).throw(RuntimeError("secret=topsecret123")),
        )
        disp = ToolDispatcher(reg, timeout_seconds=0.5, secrets=("topsecret123",))
        res_timeout = disp.dispatch(ToolCall(id="1", name="slow"))
        self.assertFalse(res_timeout.ok)
        self.assertIn("timed out", res_timeout.error or "")

        res_boom = disp.dispatch(ToolCall(id="2", name="boom"))
        self.assertFalse(res_boom.ok)
        self.assertNotIn("topsecret123", res_boom.error or "")


class TestDesktopToolsAndApproval(unittest.TestCase):
    def test_desktop_tools_registered_without_unrestricted_shell(self) -> None:
        reg = ToolRegistry()
        register_desktop_tools(reg, observer=MagicMock(spec=DesktopObserver), actions=MagicMock(spec=DesktopActions))
        self.assertIn("desktop_observe", reg.observe_names())
        self.assertIn("desktop_launch", reg.action_names())
        self.assertIn("desktop_window_manage", reg.action_names())
        for forbidden in ("shell", "bash", "exec", "sudo", "clipboard", "clipboard_read", "clipboard_write"):
            self.assertNotIn(forbidden, reg.names())

    def test_terminal_approval_handler_behavior(self) -> None:
        req = PermissionRequest("hypr_close_window", {"address": "0xabc"})
        out = PolicyOutcome(PolicyDecision.REQUIRE_APPROVAL, ActionCategory.WINDOW_DESTRUCTIVE, "May lose work")

        prompts: list[str] = []
        outputs: list[str] = []

        def _fake_in_yes(p: str) -> str:
            prompts.append(p)
            return "y"

        handler_yes = make_terminal_approval_handler(input_fn=_fake_in_yes, output_fn=outputs.append)
        self.assertTrue(handler_yes(req, out))
        self.assertEqual(prompts[-1], APPROVAL_PROMPT)

        # Default (empty input) MUST decline.
        handler_empty = make_terminal_approval_handler(input_fn=lambda _p: "", output_fn=outputs.append)
        self.assertFalse(handler_empty(req, out))

        # EOF MUST decline.
        def _eof(_p: str) -> str:
            raise EOFError()

        handler_eof = make_terminal_approval_handler(input_fn=_eof, output_fn=outputs.append)
        self.assertFalse(handler_eof(req, out))

    def test_declined_close_window_returns_useful_result_without_executing(self) -> None:
        client = MagicMock()
        policy = PermissionPolicy(
            approval_handler=make_terminal_approval_handler(
                input_fn=lambda _p: "n",
                output_fn=lambda _m: None,
            )
        )
        reg = ToolRegistry()
        register_desktop_tools(reg, client=client, policy=policy)
        disp = ToolDispatcher(reg)
        res = disp.dispatch(
            ToolCall(id="1", name="desktop_window_manage", arguments={"action": "close_window", "address": "0xabc"})
        )
        self.assertFalse(res.ok)
        self.assertTrue(res.declined)
        self.assertTrue(res.approval_required)
        self.assertIn("Approval required", res.error or "")
        client.run_verb.assert_not_called()

    def test_sudo_launch_denied_centrally(self) -> None:
        client = MagicMock()
        policy = PermissionPolicy(
            approval_handler=make_terminal_approval_handler(
                input_fn=lambda _p: "y",
                output_fn=lambda _m: None,
            )
        )
        reg = ToolRegistry()
        register_desktop_tools(reg, client=client, policy=policy)
        disp = ToolDispatcher(reg)
        res = disp.dispatch(ToolCall(id="1", name="desktop_launch", arguments={"command": ["sudo", "id"]}))
        self.assertFalse(res.ok)
        self.assertTrue(res.refused)
        self.assertFalse(res.approval_required)
        client.run_verb.assert_not_called()


class TestOrchestrator(unittest.TestCase):
    def test_multi_step_tool_execution(self) -> None:
        reg = ToolRegistry()
        reg.register(
            ToolSpec(name="step_a", description="a"),
            lambda _a: ToolExecutionResult(True, "step_a", {"value": 1}),
        )
        reg.register(
            ToolSpec(name="step_b", description="b"),
            lambda _a: ToolExecutionResult(True, "step_b", {"value": 2}),
        )
        provider = MockProvider([
            ModelResponse(tool_calls=(ToolCall(id="1", name="step_a"),)),
            ModelResponse(tool_calls=(ToolCall(id="2", name="step_b"),)),
            ModelResponse(content="Both steps done."),
        ])
        orch = JarvisOrchestrator(provider, reg, max_tool_steps=5)
        result = orch.handle_user_message("run both")
        self.assertEqual(result.stopped_reason, "completed")
        self.assertEqual(result.reply, "Both steps done.")
        self.assertEqual(result.steps_used, 3)
        self.assertEqual([t.tool for t in result.tool_trace], ["step_a", "step_b"])

    def test_max_steps_prevents_infinite_loop(self) -> None:
        reg = ToolRegistry()
        reg.register(ToolSpec(name="loop", description="l"), lambda _a: ToolExecutionResult(True, "loop", "ok"))
        provider = MockProvider([
            ModelResponse(tool_calls=(ToolCall(id=f"{i}", name="loop"),))
            for i in range(10)
        ])
        orch = JarvisOrchestrator(provider, reg, max_tool_steps=3)
        result = orch.handle_user_message("loop forever")
        self.assertEqual(result.stopped_reason, "max_steps_reached")
        self.assertEqual(result.steps_used, 3)

    def test_provider_error_handled_gracefully(self) -> None:
        provider = MockProvider([ProviderError("offline", provider="cloud", unavailable=True)])
        orch = JarvisOrchestrator(provider, ToolRegistry())
        result = orch.handle_user_message("hi")
        self.assertEqual(result.stopped_reason, "provider_error")
        self.assertIn("could not reach", result.reply.lower())
        # User turn stays recorded in context.
        self.assertEqual(len(orch.context), 1)

    def test_ordinary_desktop_tool_executes_without_prompt(self) -> None:
        client = MagicMock()
        client.run_verb.return_value = DesktopResult(ok=True, operation="desktop", data={"windows": []})
        prompt_called = False

        def _should_not_prompt(_p: str) -> str:
            nonlocal prompt_called
            prompt_called = True
            return "n"

        policy = PermissionPolicy(
            approval_handler=make_terminal_approval_handler(
                input_fn=_should_not_prompt,
                output_fn=lambda _m: None,
            )
        )
        reg = ToolRegistry()
        register_desktop_tools(reg, client=client, policy=policy)
        orch = JarvisOrchestrator(MockProvider(), reg)
        result = orch.handle_user_message("Show me my open windows.")
        self.assertFalse(prompt_called)
        self.assertEqual(result.stopped_reason, "completed")
        self.assertIn("no open windows", result.reply.lower())


if __name__ == "__main__":
    unittest.main()
