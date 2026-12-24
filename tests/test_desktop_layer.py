"""Unit tests for J.A.R.V.I.S src/desktop layer (no live desktop required)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.desktop import (  # noqa: E402
    DEFAULT_HYPRUSE_BIN,
    DEFAULT_MCP_TOOLS,
    ActionCategory,
    DesktopActions,
    DesktopObserver,
    DesktopResult,
    HypruseClient,
    HypruseExitCode,
    PermissionPolicy,
    PermissionRequest,
    PolicyDecision,
    mcp_server_config,
)


class TestPermissionPolicy(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = PermissionPolicy()

    def test_ordinary_actions_allowed_without_confirmation(self) -> None:
        for req in (
            PermissionRequest("desktop"),
            PermissionRequest("screenshot"),
            PermissionRequest("launch", {"command": ["firefox"]}),
            PermissionRequest("launch", {"command": ["/usr/bin/helium-browser"]}),
            PermissionRequest("launch", {"command": ["/usr/bin/helium-browser", "https://www.youtube.com"]}),
            PermissionRequest("launch", {"command": ["/usr/local/bin/my-app"]}),
            PermissionRequest("click_ui", {"name": "Increment Counter"}),
            PermissionRequest("pointer_move", {"x": 4000, "y": 400}),
            PermissionRequest("pointer_click", {"button": "left"}),
            PermissionRequest("pointer_scroll", {"dy": 5, "window": "0x123"}),
            PermissionRequest("keyboard_type", {"text": "hello world"}),
            PermissionRequest("keyboard_key", {"combo": "ctrl+s"}),
            PermissionRequest("hypr_workspace", {"subargs": ["workspace", "2"]}),
            PermissionRequest("hypr_close_window", {"address": "0x1"}, is_agent_window=True),
        ):
            outcome = self.policy.evaluate(req)
            self.assertEqual(outcome.decision, PolicyDecision.ALLOW, req)

    def test_privilege_escalation_denied(self) -> None:
        for binary in ("sudo", "pkexec", "doas", "su", "/usr/bin/sudo"):
            outcome = self.policy.evaluate(PermissionRequest("launch", {"command": [binary, "id"]}))
            self.assertEqual(outcome.decision, PolicyDecision.DENY, binary)
            self.assertEqual(outcome.category, ActionCategory.PRIVILEGE_ESCALATION)

    def test_sensitive_actions_require_approval(self) -> None:
        cases = [
            (PermissionRequest("hypr_close_window", {"address": "0xabc"}), ActionCategory.WINDOW_DESTRUCTIVE),
            (PermissionRequest("clipboard_read"), ActionCategory.CLIPBOARD),
            (PermissionRequest("clipboard_write"), ActionCategory.CLIPBOARD),
            (PermissionRequest("click_ui", {"name": "Buy Now"}), ActionCategory.PURCHASE),
            (PermissionRequest("click_ui", {"name": "Send Email"}), ActionCategory.SEND_MESSAGE),
            (PermissionRequest("click_ui", {"name": "Delete Permanently"}), ActionCategory.DESTRUCTIVE),
            (PermissionRequest("click_ui", {"name": "API Key"}), ActionCategory.CREDENTIAL_ACCESS),
            (PermissionRequest("click_ui", {"name": "Continue"}, allow_auth=True), ActionCategory.CREDENTIAL_ACCESS),
            (PermissionRequest("launch", {"command": ["pacman", "-S", "foo"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/usr/bin/pacman", "-S", "foo"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/usr/bin/systemctl", "restart", "foo"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/usr/bin/nano", "/etc/fstab"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/usr/bin/cp", "a", "/usr/share/foo"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/usr/share/foo/script.sh"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/etc/evil.sh"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["/usr/bin/../etc/evil.sh"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("launch", {"command": ["nano", "~/.config/hypr/hyprland.lua"]}), ActionCategory.SYSTEM_CHANGE),
            (PermissionRequest("keyboard_type", {"text": "rm -rf /tmp/foo"}), ActionCategory.DESTRUCTIVE),
            (PermissionRequest("keyboard_type", {"text": "cat /etc/shadow"}), ActionCategory.SYSTEM_CHANGE),
        ]
        for req, expected_cat in cases:
            outcome = self.policy.evaluate(req)
            self.assertEqual(outcome.decision, PolicyDecision.REQUIRE_APPROVAL, req)
            self.assertEqual(outcome.category, expected_cat, req)

    def test_sequence_escalates_to_strictest_step(self) -> None:
        outcome_approval = self.policy.evaluate(
            PermissionRequest(
                "sequence",
                {
                    "steps": [
                        {"op": "click_ui", "name": "Increment Counter"},
                        {"op": "click_ui", "name": "Place Order"},
                    ]
                },
            )
        )
        self.assertEqual(outcome_approval.decision, PolicyDecision.REQUIRE_APPROVAL)
        self.assertEqual(outcome_approval.category, ActionCategory.PURCHASE)

        outcome_deny = self.policy.evaluate(
            PermissionRequest(
                "sequence",
                {
                    "steps": [
                        {"op": "click_ui", "name": "Place Order"},
                        {"op": "launch", "command": ["sudo", "ls"]},
                    ]
                },
            )
        )
        self.assertEqual(outcome_deny.decision, PolicyDecision.DENY)

    def test_approval_handler_allows_or_blocks(self) -> None:
        approving = PermissionPolicy(approval_handler=lambda req, out: True)
        ok, _ = approving.authorize(PermissionRequest("clipboard_read"))
        self.assertTrue(ok)

        # Even an approving handler must never allow DENY decisions.
        ok_sudo, _ = approving.authorize(PermissionRequest("launch", {"command": ["sudo", "id"]}))
        self.assertFalse(ok_sudo)


class TestHypruseClient(unittest.TestCase):
    def test_missing_binary_returns_structured_error(self) -> None:
        client = HypruseClient(binary=Path("/nonexistent/hypruse"))
        res = client.run_verb("desktop", ["desktop"])
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, HypruseExitCode.ERROR)
        self.assertIn("not found", res.error or "")

    def test_parses_json_ok_and_refused(self) -> None:
        client = HypruseClient(binary=DEFAULT_HYPRUSE_BIN)
        with patch("src.desktop.hypruse_client.subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"ok": True, "tool": "desktop", "result": {"monitors": []}}) + "\n",
                stderr="",
            )
            res = client.run_verb("desktop", ["desktop"])
            self.assertTrue(res.ok)
            self.assertEqual(res.data, {"monitors": []})
            self.assertFalse(res.refused)

            mock_run.return_value = subprocess.CompletedProcess(
                args=[],
                returncode=3,
                stdout="",
                stderr="hypruse: refused: clipboard is opt-in",
            )
            refused = client.run_verb("clipboard_read", ["clipboard", "read"])
            self.assertFalse(refused.ok)
            self.assertTrue(refused.refused)
            self.assertEqual(refused.exit_code, HypruseExitCode.REFUSED)
            self.assertIn("opt-in", refused.error or "")

    def test_timeout_returns_no_result(self) -> None:
        client = HypruseClient(binary=DEFAULT_HYPRUSE_BIN)
        with patch(
            "src.desktop.hypruse_client.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="hypruse", timeout=1),
        ):
            res = client.run_verb("wait_for", ["wait_for", "window_open"], timeout=1.0)
            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, HypruseExitCode.NO_RESULT)
            self.assertIn("timed out", res.error or "")


class TestObserverAndActionsSeparation(unittest.TestCase):
    def test_observer_exposes_no_mutating_methods(self) -> None:
        observer = DesktopObserver()
        for forbidden in ("launch", "click_ui", "pointer_click", "keyboard_type", "hypr_close_window", "clipboard_write"):
            self.assertFalse(hasattr(observer, forbidden), f"Observer must not expose {forbidden}")

    def test_observer_builds_exact_cli_args(self) -> None:
        client = MagicMock(spec=HypruseClient)
        client.run_verb.return_value = DesktopResult(ok=True, operation="ui", data=[])
        obs = DesktopObserver(client=client)
        obs.ui(window="0x123", name="Save", include_all=True, offset=5)
        client.run_verb.assert_called_once_with(
            "ui", ["ui", "--window", "0x123", "--name", "Save", "--all", "--offset", "5"]
        )

    def test_actions_block_sensitive_calls_before_invoking_client(self) -> None:
        client = MagicMock(spec=HypruseClient)
        actions = DesktopActions(client=client, policy=PermissionPolicy())

        res_close = actions.hypr_close_window("0xuser")
        self.assertFalse(res_close.ok)
        self.assertTrue(res_close.approval_required)
        self.assertTrue(res_close.refused)
        client.run_verb.assert_not_called()

        res_sudo = actions.launch(["sudo", "pacman", "-S", "x"])
        self.assertFalse(res_sudo.ok)
        self.assertFalse(res_sudo.approval_required)
        self.assertEqual(res_sudo.policy.decision, PolicyDecision.DENY)
        client.run_verb.assert_not_called()

    def test_actions_execute_ordinary_calls(self) -> None:
        client = MagicMock(spec=HypruseClient)
        client.run_verb.return_value = DesktopResult(ok=True, operation="click_ui", data="ok")
        actions = DesktopActions(client=client, policy=PermissionPolicy())

        res = actions.click_ui("Increment Counter", window="0x99", then="ui")
        self.assertTrue(res.ok)
        client.run_verb.assert_called_once_with(
            "click_ui",
            ["click_ui", "Increment Counter", "--window", "0x99", "--then", "ui"],
        )

    def test_click_ui_requires_name_or_mark(self) -> None:
        client = MagicMock(spec=HypruseClient)
        actions = DesktopActions(client=client)
        res = actions.click_ui()
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, HypruseExitCode.USAGE)
        client.run_verb.assert_not_called()


class TestMcpConfig(unittest.TestCase):
    def test_mcp_config_defaults_safe(self) -> None:
        cfg = mcp_server_config()
        self.assertEqual(cfg["args"], ["serve"])
        self.assertNotIn("HYPRUSE_CLIPBOARD", cfg["env"])
        self.assertNotIn("HYPRUSE_READONLY", cfg["env"])
        self.assertEqual(len(DEFAULT_MCP_TOOLS), 14)
        self.assertNotIn("clipboard", DEFAULT_MCP_TOOLS)

    def test_mcp_config_opt_in_flags(self) -> None:
        cfg = mcp_server_config(enable_clipboard=True, readonly=True)
        self.assertEqual(cfg["env"]["HYPRUSE_CLIPBOARD"], "1")
        self.assertEqual(cfg["env"]["HYPRUSE_READONLY"], "1")


if __name__ == "__main__":
    unittest.main()
