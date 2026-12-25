"""Tests for Phase F3 HUD NDJSON protocol, Unix-socket security, bridge, and approvals."""

from __future__ import annotations

import json
import socket
import stat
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

from src.audit import AuditStatus, AuditStore  # noqa: E402
from src.brain import MockProvider  # noqa: E402
from src.desktop import PermissionPolicy  # noqa: E402
from src.desktop.models import ActionCategory, PermissionRequest, PolicyOutcome  # noqa: E402
from src.memory import MemoryStore  # noqa: E402
from src.runtime import (  # noqa: E402
    JarvisOrchestrator,
    ToolDispatcher,
    ToolRegistry,
    register_desktop_tools,
)
from src.ui import (  # noqa: E402
    MAX_MESSAGE_BYTES,
    HudBridgeService,
    HudSocketServer,
    ProtocolError,
    encode_message,
    parse_client_message,
)
from src.voice import VoiceState  # noqa: E402


def _recv_line(sock: socket.socket, timeout: float = 3.0) -> dict:
    sock.settimeout(timeout)
    buf = bytearray()
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("Socket closed before newline.")
        buf.extend(chunk)
    line, _, _ = buf.partition(b"\n")
    return json.loads(line.decode("utf-8"))


class _ClientConn:
    def __init__(self, path: Path) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(str(path))
        self.sock.settimeout(3.0)
        self._buf = bytearray()

    def send(self, payload: dict) -> None:
        self.sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))

    def recv(self, timeout: float = 3.0) -> dict:
        self.sock.settimeout(timeout)
        while b"\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise EOFError("Socket closed.")
            self._buf.extend(chunk)
        line, _, rest = self._buf.partition(b"\n")
        self._buf = bytearray(rest)
        return json.loads(line.decode("utf-8"))

    def recv_until(self, msg_type: str, timeout: float = 3.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            msg = self.recv(timeout=max(0.2, deadline - time.monotonic()))
            if msg.get("type") == msg_type:
                return msg
        raise TimeoutError(f"Did not receive '{msg_type}' within {timeout}s.")

    def close(self) -> None:
        self.sock.close()


class TestHudProtocol(unittest.TestCase):
    def test_valid_messages_and_roundtrip(self) -> None:
        raw = encode_message("send_message", {"text": "Hello JARVIS"}, request_id="r1")
        parsed = parse_client_message(raw)
        self.assertEqual(parsed["type"], "send_message")
        self.assertEqual(parsed["text"], "Hello JARVIS")
        self.assertEqual(parsed["id"], "r1")

    def test_rejects_invalid_oversized_and_unknown(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_client_message("not json")
        with self.assertRaises(ProtocolError):
            parse_client_message(json.dumps(["array"]))
        with self.assertRaises(ProtocolError):
            parse_client_message(json.dumps({"type": "shell_exec", "cmd": "ls"}))
        with self.assertRaises(ProtocolError):
            parse_client_message(json.dumps({"type": "audit_clear"}))
        with self.assertRaises(ProtocolError):
            parse_client_message(json.dumps({"type": "send_message", "text": "   "}))
        with self.assertRaises(ProtocolError):
            parse_client_message(json.dumps({"type": "approval_respond", "request_id": "x", "approved": "yes"}))
        with self.assertRaises(ProtocolError):
            parse_client_message("x" * (MAX_MESSAGE_BYTES + 1))


class TestHudBridgeAndSocket(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.sock_path = self.tmp / "hud.sock"
        self.mem = MemoryStore(self.tmp / "mem.db")
        self.audit = AuditStore(self.tmp / "audit.db")
        self.reg = ToolRegistry()
        self.desktop_client = MagicMock()
        self.disp = ToolDispatcher(self.reg, audit_store=self.audit)
        self.orch = JarvisOrchestrator(
            MockProvider(),
            self.reg,
            dispatcher=self.disp,
            memory_store=self.mem,
        )
        self.bridge = HudBridgeService(
            self.orch,
            memory_store=self.mem,
            audit_store=self.audit,
            approval_timeout_seconds=1.5,
        )
        policy = PermissionPolicy(approval_handler=self.bridge.make_approval_handler())
        register_desktop_tools(self.reg, client=self.desktop_client, policy=policy)
        self.server = HudSocketServer(self.bridge, socket_path=self.sock_path)
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self._td.cleanup()

    def test_socket_permissions_and_cleanup(self) -> None:
        mode = stat.S_IMODE(self.sock_path.stat().st_mode)
        self.assertEqual(mode, 0o600)
        self.server.stop()
        self.assertFalse(self.sock_path.exists())

    def test_refuses_symlink_socket_path(self) -> None:
        link = self.tmp / "link.sock"
        link.symlink_to(self.tmp / "nonexistent")
        other = HudSocketServer(self.bridge, socket_path=link)
        with self.assertRaises(RuntimeError):
            other.start()

    def test_conversation_memory_audit_voice_and_reconnect(self) -> None:
        c = _ClientConn(self.sock_path)
        try:
            snap = c.recv()
            self.assertEqual(snap["type"], "state_snapshot")
            self.assertEqual(snap["provider"], "mock")

            # Ping
            c.send({"type": "ping", "id": "p1"})
            pong = c.recv_until("pong")
            self.assertEqual(pong["id"], "p1")

            # Conversation round-trip
            c.send({"type": "send_message", "text": "Hello JARVIS."})
            reply = c.recv_until("chat_append")
            if reply.get("role") == "user":
                reply = c.recv_until("chat_append")
            self.assertIn("Good day", reply["text"])

            # Memory save + search + secret rejection + delete
            c.send({"type": "memory_save", "content": "Prefer cyan HUD theme", "category": "preference"})
            saved = c.recv_until("memory_saved")
            mem_id = saved["record"]["id"]
            self.assertEqual(len(saved["memories"]), 1)

            c.send({"type": "memory_save", "content": "password=supersecret123"})
            err = c.recv_until("error")
            self.assertIn("sensitive", err["error"].lower())

            c.send({"type": "memory_search", "query": "cyan"})
            found = c.recv_until("memory_updated")
            self.assertEqual(len(found["memories"]), 1)

            c.send({"type": "memory_delete", "memory_id": mem_id})
            deleted = c.recv_until("memory_deleted")
            self.assertEqual(len(deleted["memories"]), 0)

            # Audit read-only
            self.audit.record(tool_name="desktop_observe", status=AuditStatus.SUCCEEDED)
            c.send({"type": "audit_recent", "limit": 10})
            aud = c.recv_until("audit_updated")
            self.assertGreaterEqual(len(aud["audit"]), 1)

            # Voice state update & missing session hint
            self.bridge.on_voice_state(VoiceState.LISTENING, "Listening...")
            vs = c.recv_until("voice_state")
            self.assertEqual(vs["voice_state"], "listening")

            c.send({"type": "voice_ptt"})
            verr = c.recv_until("error")
            self.assertIn("voice", verr["error"].lower())

            # Interrupt (Milestone H emits explicit 'interrupted' state for HUD clarity)
            c.send({"type": "interrupt"})
            st = c.recv_until("state")
            self.assertEqual(st["assistant_state"], "interrupted")
        finally:
            c.close()

        # Reconnect cleanly
        c2 = _ClientConn(self.sock_path)
        try:
            snap2 = c2.recv()
            self.assertEqual(snap2["type"], "state_snapshot")
            self.assertTrue(len(snap2["conversation"]) >= 2)
        finally:
            c2.close()

    def test_approval_approve_deny_and_disconnect_fails_closed(self) -> None:
        handler = self.bridge.make_approval_handler()
        req = PermissionRequest("hypr_close_window", {"address": "0x123"})
        outcome = PolicyOutcome(
            decision=PermissionPolicy().evaluate(req).decision,
            category=ActionCategory.WINDOW_DESTRUCTIVE,
            reason="May discard unsaved work",
        )

        # 1) Explicit approve
        c = _ClientConn(self.sock_path)
        try:
            c.recv()  # initial snapshot
            result_box: list[bool] = []
            t = threading.Thread(target=lambda: result_box.append(handler(req, outcome)))
            t.start()
            ap = c.recv_until("approval_request")
            self.assertEqual(ap["action"], "hypr_close_window")
            c.send({"type": "approval_respond", "request_id": ap["request_id"], "approved": True})
            t.join(timeout=2.0)
            self.assertEqual(result_box, [True])

            # 2) Explicit deny
            result_deny: list[bool] = []
            t2 = threading.Thread(target=lambda: result_deny.append(handler(req, outcome)))
            t2.start()
            ap2 = c.recv_until("approval_request")
            c.send({"type": "approval_respond", "request_id": ap2["request_id"], "approved": False})
            t2.join(timeout=2.0)
            self.assertEqual(result_deny, [False])

            # 3) Disconnect fails closed -> DENIED
            result_disc: list[bool] = []
            t3 = threading.Thread(target=lambda: result_disc.append(handler(req, outcome)))
            t3.start()
            c.recv_until("approval_request")
            c.close()
            t3.join(timeout=2.0)
            self.assertEqual(result_disc, [False])
        finally:
            c.close()

        # Verify sudo never executes or invokes approval
        from src.brain import ToolCall
        res_sudo = self.disp.dispatch(ToolCall(id="s2", name="desktop_launch", arguments={"command": ["sudo", "id"]}))
        self.assertFalse(res_sudo.ok)
        self.assertTrue(res_sudo.refused)
        self.desktop_client.run_verb.assert_not_called()

        statuses = [e.status for e in self.audit.recent(limit=20)]
        self.assertIn("approved", statuses)
        self.assertIn("declined", statuses)
        self.assertIn("denied", statuses)


if __name__ == "__main__":
    unittest.main()
