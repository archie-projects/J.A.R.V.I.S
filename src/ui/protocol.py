"""Validated NDJSON IPC protocol for the J.A.R.V.I.S. Orb and HUD.

All messages are newline-delimited UTF-8 JSON objects capped at 64 KiB.
"""

from __future__ import annotations

import json
from typing import Any

MAX_MESSAGE_BYTES = 65_536

CLIENT_MESSAGE_TYPES = frozenset({
    "ping",
    "get_state",
    "get_voice_diagnostics",
    "send_message",
    "interrupt",
    "voice_start",
    "voice_stop",
    "voice_ptt",
    "voice_stop_speaking",
    "memory_list",
    "memory_search",
    "memory_save",
    "memory_delete",
    "audit_recent",
    "approval_respond",
    "hud_toggle",
    "task_list",
    "task_status",
    "task_start",
    "task_cancel",
    "task_pause",
    "task_retry",
    "task_continue",
    "schedule_list",
    "schedule_cancel",
    "skill_list",
    "specialist_list",
    "monitor_list",
    "monitor_inspect",
    "monitor_pause",
    "monitor_resume",
    "monitor_run_now",
    "monitor_events",
    "notification_list",
})


class ProtocolError(ValueError):
    """Raised when an IPC message violates format, size, or schema rules."""


def encode_message(msg_type: str, payload: dict[str, Any] | None = None, *, request_id: str | None = None) -> bytes:
    """Serialize a validated NDJSON message line (UTF-8 with trailing newline)."""
    frame: dict[str, Any] = {"type": str(msg_type)}
    if request_id is not None:
        frame["id"] = str(request_id)
    if payload is not None:
        frame.update(payload)
    encoded = (json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_MESSAGE_BYTES:
        raise ProtocolError(f"Encoded IPC message exceeds {MAX_MESSAGE_BYTES} bytes.")
    return encoded


def parse_client_message(raw_line: bytes | str) -> dict[str, Any]:
    """Validate and decode a single NDJSON message sent by the HUD client."""
    raw_bytes = raw_line.encode("utf-8") if isinstance(raw_line, str) else raw_line
    if len(raw_bytes) > MAX_MESSAGE_BYTES:
        raise ProtocolError(f"Message exceeds maximum allowed size ({MAX_MESSAGE_BYTES} bytes).")
    text = raw_bytes.decode("utf-8", errors="strict").strip()
    if not text:
        raise ProtocolError("Empty message.")

    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Invalid JSON: {exc.msg}") from exc

    if not isinstance(obj, dict):
        raise ProtocolError("IPC message must be a JSON object.")

    msg_type = obj.get("type")
    if not isinstance(msg_type, str) or msg_type not in CLIENT_MESSAGE_TYPES:
        raise ProtocolError(f"Unsupported or missing message type: {msg_type!r}")

    _validate_fields(msg_type, obj)
    return obj


def _validate_fields(msg_type: str, obj: dict[str, Any]) -> None:
    if msg_type == "send_message":
        text = obj.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ProtocolError("send_message requires non-empty string field 'text'.")
        if len(text) > 16_000:
            raise ProtocolError("send_message text exceeds 16000 characters.")
    elif msg_type == "approval_respond":
        if not isinstance(obj.get("request_id"), str) or not obj["request_id"].strip():
            raise ProtocolError("approval_respond requires non-empty string 'request_id'.")
        if not isinstance(obj.get("approved"), bool):
            raise ProtocolError("approval_respond requires boolean 'approved'.")
    elif msg_type == "memory_save":
        content = obj.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ProtocolError("memory_save requires non-empty string 'content'.")
    elif msg_type == "memory_delete":
        if not isinstance(obj.get("memory_id"), int) or isinstance(obj.get("memory_id"), bool):
            raise ProtocolError("memory_delete requires integer 'memory_id'.")
    elif msg_type == "memory_search":
        if "query" in obj and not isinstance(obj["query"], str):
            raise ProtocolError("memory_search 'query' must be a string.")
    elif msg_type == "audit_recent":
        if "limit" in obj and (not isinstance(obj["limit"], int) or isinstance(obj["limit"], bool)):
            raise ProtocolError("audit_recent 'limit' must be an integer.")
    elif msg_type == "task_start":
        goal = obj.get("goal")
        if not isinstance(goal, str) or not goal.strip():
            raise ProtocolError("task_start requires non-empty string 'goal'.")
        if len(goal) > 8_000:
            raise ProtocolError("task_start goal exceeds 8000 characters.")
    elif msg_type in ("task_status", "task_cancel", "task_pause", "task_retry", "task_continue"):
        if "task_id" in obj and obj["task_id"] is not None and not isinstance(obj["task_id"], str):
            raise ProtocolError(f"{msg_type} 'task_id' must be a string.")
    elif msg_type == "schedule_cancel":
        sid = obj.get("schedule_id")
        if not isinstance(sid, str) or not sid.strip():
            raise ProtocolError("schedule_cancel requires non-empty string 'schedule_id'.")
    elif msg_type in ("monitor_inspect", "monitor_pause", "monitor_resume", "monitor_run_now"):
        mid = obj.get("monitor_id")
        if not isinstance(mid, str) or not mid.strip():
            raise ProtocolError(f"{msg_type} requires non-empty string 'monitor_id'.")
