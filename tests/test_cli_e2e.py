"""End-to-end CLI interaction tests using MockProvider (no API key needed)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.desktop import DesktopResult, PermissionPolicy  # noqa: E402
from src.interfaces import build_orchestrator, run_repl  # noqa: E402
from src.runtime import (  # noqa: E402
    JarvisOrchestrator,
    RuntimeConfig,
    ToolRegistry,
    make_terminal_approval_handler,
    register_desktop_tools,
)
from src.brain import MockProvider  # noqa: E402


class TestCliEndToEnd(unittest.TestCase):
    def test_cli_show_config_redacts_api_key(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.main", "--show-config"],
            cwd=PROJECT_ROOT,
            env={
                "PATH": "/usr/bin:/bin",
                "JARVIS_CLOUD_API_KEY": "sk-never-print-this-secret",
            },
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["cloud_api_key"], "<set>")
        self.assertNotIn("sk-never-print-this-secret", proc.stdout)

    def test_cli_once_greeting_with_mock_provider(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.main", "--provider", "mock", "--once", "Hello JARVIS."],
            cwd=PROJECT_ROOT,
            env={
                "PATH": "/usr/bin:/bin",
                "JARVIS_MEMORY_ENABLED": "false",
                "JARVIS_AUDIT_ENABLED": "false",
            },
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Good day", proc.stdout)

    def test_repl_full_interactive_session(self) -> None:
        client = MagicMock()

        def _fake_run_verb(op: str, args: list[str], **_kwargs):
            if op == "desktop":
                return DesktopResult(
                    ok=True,
                    operation="desktop",
                    data={
                        "windows": [
                            {"workspace": 1, "class": "Code", "title": "J.A.R.V.I.S", "address": "0x111"}
                        ]
                    },
                )
            if op == "launch":
                return DesktopResult(ok=True, operation="launch", data={"address": "0x222", "class": "firefox"})
            return DesktopResult(ok=True, operation=op, data={})

        client.run_verb.side_effect = _fake_run_verb

        inputs = iter([
            "Hello JARVIS.",
            "/tools",
            "/config",
            "Show me my open windows.",
            "Open firefox",
            "close window 0x111",
            "n",  # decline approval for closing user window
            "test sudo",
            "/clear",
            "/exit",
        ])
        outputs: list[str] = []

        policy = PermissionPolicy(
            approval_handler=make_terminal_approval_handler(
                input_fn=lambda _p: next(inputs),
                output_fn=outputs.append,
            )
        )
        reg = ToolRegistry()
        register_desktop_tools(reg, client=client, policy=policy)
        orch = JarvisOrchestrator(MockProvider(), reg)
        cfg = RuntimeConfig(provider="mock")

        rc = run_repl(
            orch,
            cfg,
            input_fn=lambda _p: next(inputs),
            output_fn=outputs.append,
        )
        self.assertEqual(rc, 0)
        transcript = "\n".join(outputs)
        self.assertIn("Good day", transcript)
        self.assertIn("Observe tools", transcript)
        self.assertIn("desktop_observe", transcript)
        self.assertIn("Code: J.A.R.V.I.S (0x111)", transcript)
        self.assertIn("firefox", transcript)
        self.assertIn("Approval Required", transcript)
        self.assertIn("declined", transcript.lower())
        self.assertIn("refused by policy", transcript.lower())
        self.assertIn("Session history cleared", transcript)
        self.assertIn("Goodbye", transcript)

    def test_build_orchestrator_registers_desktop_tools(self) -> None:
        cfg = RuntimeConfig(provider="mock", memory_enabled=False, audit_enabled=False)
        orch = build_orchestrator(cfg, register_desktop=True, interactive_approval=False)
        self.assertIn("desktop_observe", orch.registry)
        self.assertIn("desktop_launch", orch.registry)


if __name__ == "__main__":
    unittest.main()
