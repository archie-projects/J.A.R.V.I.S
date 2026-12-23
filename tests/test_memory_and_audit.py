"""Comprehensive tests for Phase F2 persistent memory, SQLite audit, and integration."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.audit import AuditStatus, AuditStore, detect_sensitive, redact_audit_text, sanitize_for_audit  # noqa: E402
from src.brain import Message, MockProvider, ModelResponse, ToolCall, ToolSpec  # noqa: E402
from src.desktop import DesktopResult, PermissionPolicy  # noqa: E402
from src.interfaces.cli import build_orchestrator  # noqa: E402
from src.memory import MemoryCategory, MemorySecurityError, MemoryStore  # noqa: E402
from src.runtime import (  # noqa: E402
    JarvisOrchestrator,
    RuntimeConfig,
    ToolDispatcher,
    ToolExecutionResult,
    ToolRegistry,
    make_terminal_approval_handler,
    register_desktop_tools,
    register_memory_tools,
)


class TestMemoryStore(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "memory.db"
        self.store = MemoryStore(self.db_path, secrets=("my-runtime-secret-xyz",))

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_crud_and_search_filtering(self) -> None:
        rec = self.store.add(
            "User prefers concise bullet summaries",
            category=MemoryCategory.PREFERENCE,
            tags=["Style", "output"],
            project="J.A.R.V.I.S.",
            importance=5,
            confidence=0.95,
            source="user",
        )
        self.assertEqual(rec.category, "preference")
        self.assertEqual(rec.tags, ("style", "output"))
        self.assertEqual(self.store.get(rec.id).content, rec.content)

        # Update
        updated = self.store.update(rec.id, content="User prefers concise markdown replies", importance=4)
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertEqual(updated.importance, 4)
        self.assertEqual(updated.content, "User prefers concise markdown replies")

        # Search by keyword, category, tag, project
        self.store.add("RTX 5050 has 8GB VRAM", category="fact", tags=["hardware"], project="J.A.R.V.I.S.", importance=4)
        hits = self.store.search("markdown replies", category="preference", tags=["style"], project="J.A.R.V.I.S.")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].id, rec.id)

        hw = self.store.search("vram", category="fact")
        self.assertEqual(len(hw), 1)

        # Delete
        self.assertTrue(self.store.delete(rec.id))
        self.assertIsNone(self.store.get(rec.id))
        self.assertFalse(self.store.delete(rec.id))

    def test_expiration_and_purge(self) -> None:
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        old = self.store.add("temporary note", expires_at=past)
        keep = self.store.add("valid note", expires_at=future)

        self.assertIsNone(self.store.get(old.id))
        self.assertIsNotNone(self.store.get(old.id, include_expired=True))
        self.assertIsNotNone(self.store.get(keep.id))
        self.assertEqual(len(self.store.list_memories()), 1)
        self.assertEqual(self.store.purge_expired(), 1)
        self.assertIsNone(self.store.get(old.id, include_expired=True))

    def test_duplicate_prevention(self) -> None:
        first = self.store.add("Use Hypruse for Wayland control", category="decision", project="J.A.R.V.I.S.")
        with self.assertRaises(ValueError):
            self.store.add("  use   hypruse for wayland control ", category="decision", project="j.a.r.v.i.s.")
        reused = self.store.add(
            "use hypruse for wayland control",
            category="decision",
            project="J.A.R.V.I.S.",
            reject_duplicates=False,
        )
        self.assertEqual(reused.id, first.id)

    def test_sensitive_data_rejected(self) -> None:
        bad_samples = [
            "my api key is sk-abcdef1234567890",
            "NVIDIA key nvapi-1234567890abcdef",
            "password = hunter2password",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n-----END RSA PRIVATE KEY-----",
            "Your OTP code is 482913",
            "card 4532 0151 1283 0366",
            "contains my-runtime-secret-xyz inside",
        ]
        for sample in bad_samples:
            with self.assertRaises(MemorySecurityError, msg=sample):
                self.store.add(sample)
        self.assertEqual(len(self.store.list_memories()), 0)

    def test_bounded_context_formatting(self) -> None:
        for i in range(10):
            self.store.add(f"Project preference number {i}: keep responses concise and accurate " + ("x" * 60))
        ctx = self.store.format_for_context("preference concise", max_items=3, max_chars=260)
        self.assertLessEqual(len(ctx), 260)
        self.assertIn("Relevant saved memories", ctx)


class TestAuditStore(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "audit.db"
        self.store = AuditStore(self.db_path, secrets=("top-secret-token-999",))

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_record_filter_export_and_redaction(self) -> None:
        e1 = self.store.record(
            tool_name="desktop_launch",
            action_name="desktop_launch",
            category="action",
            target="firefox",
            approval_status="not_required",
            status=AuditStatus.SUCCEEDED,
            duration_ms=12.4,
            summary="Launched firefox with key nvapi-1234567890abcdef",
            metadata={
                "password": "my-password",
                "clipboard": "secret clipboard text",
                "screenshot_bytes": b"\x89PNG\r\n",
                "note": "OTP is 123456 and top-secret-token-999 card 4532-0151-1283-0366",
            },
        )
        e2 = self.store.record(
            tool_name="hypr_close_window",
            action_name="hypr_close_window",
            category="window_destructive",
            target="0xabc",
            approval_status="declined",
            status=AuditStatus.DECLINED,
            failure_reason="User declined.",
        )
        self.assertNotIn("nvapi-1234567890abcdef", e1.summary)
        self.assertEqual(e1.metadata["password"], "[REDACTED]")
        self.assertIn("redacted:clipboard", e1.metadata["clipboard"])
        self.assertIn("omitted:binary_image", e1.metadata["screenshot_bytes"])
        self.assertNotIn("123456", e1.metadata["note"])
        self.assertNotIn("top-secret-token-999", e1.metadata["note"])
        self.assertNotIn("4532-0151-1283-0366", e1.metadata["note"])

        self.assertEqual(self.store.count(), 2)
        self.assertEqual(self.store.get(e2.id).status, "declined")
        self.assertEqual(len(self.store.recent(status="declined")), 1)
        self.assertEqual(len(self.store.recent(action="desktop_launch")), 1)

        export_path = Path(self._td.name) / "report.json"
        exported = self.store.export_json(export_path)
        self.assertEqual(exported, 2)
        text = export_path.read_text(encoding="utf-8")
        self.assertNotIn("my-password", text)
        self.assertNotIn("secret clipboard text", text)

    def test_append_only_and_confirmed_clear(self) -> None:
        self.store.record(tool_name="desktop_observe", status=AuditStatus.ALLOWED)
        self.assertFalse(hasattr(self.store, "update"))
        self.assertFalse(hasattr(self.store, "delete"))
        with self.assertRaises(PermissionError):
            self.store.clear(confirm=False)
        self.assertEqual(self.store.count(), 1)
        removed = self.store.clear(confirm=True)
        self.assertEqual(removed, 1)
        self.assertEqual(self.store.count(), 0)

    def test_db_failure_does_not_crash_or_allow_denied_action(self) -> None:
        # Force record() failure via monkeypatch and verify dispatcher still denies sudo!
        failing_audit = AuditStore(self.db_path)
        failing_audit.record = MagicMock(side_effect=sqlite3.OperationalError("disk full"))  # type: ignore[method-assign]
        client = MagicMock()
        reg = ToolRegistry()
        register_desktop_tools(reg, client=client, policy=PermissionPolicy())
        disp = ToolDispatcher(reg, audit_store=failing_audit)

        res = disp.dispatch(ToolCall(id="1", name="desktop_launch", arguments={"command": ["sudo", "id"]}))
        self.assertFalse(res.ok)
        self.assertTrue(res.refused)
        client.run_verb.assert_not_called()

    def test_redactor_detects_env_secrets(self) -> None:
        old = os.environ.get("TEST_CUSTOM_API_KEY")
        os.environ["TEST_CUSTOM_API_KEY"] = "ultra_secret_env_value_99"
        try:
            self.assertIsNotNone(detect_sensitive("oops ultra_secret_env_value_99"))
            self.assertNotIn("ultra_secret_env_value_99", redact_audit_text("oops ultra_secret_env_value_99"))
            self.assertEqual(sanitize_for_audit(b"123"), "<omitted:bytes len=3>")
        finally:
            if old is None:
                os.environ.pop("TEST_CUSTOM_API_KEY", None)
            else:
                os.environ["TEST_CUSTOM_API_KEY"] = old


class TestRuntimeAndCliIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.mem_db = Path(self._td.name) / "mem.db"
        self.audit_db = Path(self._td.name) / "audit.db"
        self.mem = MemoryStore(self.mem_db)
        self.audit = AuditStore(self.audit_db)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_orchestrator_injects_bounded_memory_without_polluting_history(self) -> None:
        self.mem.add("User uses CachyOS with Hyprland 0.57.2", category="fact", project="J.A.R.V.I.S.", importance=5)
        provider = MockProvider([ModelResponse(content="Got it.")])
        orch = JarvisOrchestrator(
            provider,
            ToolRegistry(),
            memory_store=self.mem,
            memory_project="J.A.R.V.I.S.",
        )
        res = orch.handle_user_message("Which Hyprland setup do I use?")
        self.assertEqual(res.reply, "Got it.")
        sent_messages = provider.calls[0]
        self.assertTrue(any("Hyprland 0.57.2" in m.content for m in sent_messages))
        # ConversationContext only stores user + assistant turns (memory stays separate).
        self.assertEqual(len(orch.context), 2)

    def test_approval_and_tool_outcomes_recorded_in_audit(self) -> None:
        client = MagicMock()
        client.run_verb.return_value = DesktopResult(ok=True, operation="desktop", data={"windows": []})
        policy = PermissionPolicy(
            approval_handler=make_terminal_approval_handler(
                input_fn=lambda _p: "n",
                output_fn=lambda _m: None,
                audit_store=self.audit,
            )
        )
        reg = ToolRegistry()
        register_desktop_tools(reg, client=client, policy=policy)
        register_memory_tools(reg, self.mem, default_project="J.A.R.V.I.S.")
        disp = ToolDispatcher(reg, audit_store=self.audit)

        # Unknown tool -> blocked
        disp.dispatch(ToolCall(id="1", name="rm_rf_everything", arguments={}))
        # Declined close window -> declined recorded by both approval handler and dispatcher
        disp.dispatch(ToolCall(id="2", name="desktop_window_manage", arguments={"action": "close_window", "address": "0x1"}))
        # Ordinary observe -> succeeded
        disp.dispatch(ToolCall(id="3", name="desktop_observe", arguments={}))
        # Explicit memory save rejecting secret -> denied
        res_bad_mem = disp.dispatch(ToolCall(id="4", name="memory_save", arguments={"content": "password=abc123456"}))
        self.assertFalse(res_bad_mem.ok)
        self.assertTrue(res_bad_mem.refused)

        statuses = [e.status for e in self.audit.recent(limit=20)]
        self.assertIn("blocked", statuses)
        self.assertIn("declined", statuses)
        self.assertIn("succeeded", statuses)
        self.assertIn("denied", statuses)

    def test_cli_memory_and_audit_commands_with_temp_dbs(self) -> None:
        env = {
            "PATH": "/usr/bin:/bin",
            "JARVIS_MEMORY_DB_PATH": str(self.mem_db),
            "JARVIS_AUDIT_DB_PATH": str(self.audit_db),
            "JARVIS_CLOUD_API_KEY": "sk-cli-secret-must-hide",
        }
        # Show config hides DB contents and secrets
        sc = subprocess.run([sys.executable, "-m", "src.main", "--show-config"], cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(sc.returncode, 0, sc.stderr)
        self.assertNotIn("sk-cli-secret-must-hide", sc.stdout)
        self.assertIn(str(self.mem_db), sc.stdout)

        # Add memory
        add = subprocess.run(
            [sys.executable, "-m", "src.main", "--memory-add", "Prefer Fish shell scripts", "--memory-category", "preference", "--memory-tags", "shell,fish"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(add.returncode, 0, add.stderr)
        mem_id = json.loads(add.stdout)["id"]

        # Reject secret in memory CLI
        bad = subprocess.run(
            [sys.executable, "-m", "src.main", "--memory-add", "api_key=nvapi-1234567890abcdef"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn("nvapi-1234567890abcdef", bad.stderr)

        # List & search
        srch = subprocess.run(
            [sys.executable, "-m", "src.main", "--memory-search", "Fish shell"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(srch.returncode, 0, srch.stderr)
        self.assertEqual(len(json.loads(srch.stdout)), 1)

        # Delete requires confirmation (empty stdin cancels!)
        cancel_del = subprocess.run(
            [sys.executable, "-m", "src.main", "--memory-delete", str(mem_id)],
            cwd=PROJECT_ROOT, env=env, input="\n", capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(cancel_del.returncode, 0)
        self.assertIsNotNone(self.mem.get(mem_id))

        # Confirmed delete
        ok_del = subprocess.run(
            [sys.executable, "-m", "src.main", "--memory-delete", str(mem_id), "--yes"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(ok_del.returncode, 0)
        self.assertIsNone(self.mem.get(mem_id))

        # Seed audit and verify recent + export
        self.audit.record(tool_name="desktop_observe", status=AuditStatus.SUCCEEDED, summary="ok")
        rec = subprocess.run(
            [sys.executable, "-m", "src.main", "--audit-recent"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(rec.returncode, 0, rec.stderr)
        self.assertEqual(len(json.loads(rec.stdout)), 1)

        out_file = Path(self._td.name) / "audit_export.json"
        exp = subprocess.run(
            [sys.executable, "-m", "src.main", "--audit-export", str(out_file)],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(exp.returncode, 0, exp.stderr)
        self.assertTrue(out_file.is_file())
        self.assertEqual(json.loads(out_file.read_text())["count"], 1)

    def test_build_orchestrator_wires_memory_and_audit_gracefully(self) -> None:
        cfg = RuntimeConfig(
            provider="mock",
            memory_db_path=self.mem_db,
            audit_db_path=self.audit_db,
        )
        orch = build_orchestrator(cfg, register_desktop=True, interactive_approval=False)
        self.assertIn("memory_search", orch.registry)
        self.assertIn("memory_save", orch.registry)
        self.assertIs(orch.memory_store is not None, True)
        self.assertIs(orch.dispatcher.audit_store is not None, True)


if __name__ == "__main__":
    unittest.main()
