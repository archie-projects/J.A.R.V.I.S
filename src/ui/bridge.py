"""Secure Unix-domain socket bridge connecting the Quickshell HUD to J.A.R.V.I.S."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import socket
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from src.audit import AuditStatus, AuditStore, sanitize_for_audit
from src.desktop.models import ActionCategory, PermissionRequest, PolicyOutcome
from src.desktop.policy import ApprovalHandler
from src.memory import MemorySecurityError, MemoryStore
from src.runtime import JarvisOrchestrator, RuntimeConfig
from src.voice import VoiceConfig, VoiceSession, VoiceState, WakeWordListener

from .protocol import MAX_MESSAGE_BYTES, ProtocolError, encode_message, parse_client_message

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MAX_CLIENTS = 8

_HIGH_RISK_CATEGORIES = frozenset({
    ActionCategory.DESTRUCTIVE,
    ActionCategory.PURCHASE,
    ActionCategory.SEND_MESSAGE,
    ActionCategory.CREDENTIAL_ACCESS,
    ActionCategory.SYSTEM_CHANGE,
    ActionCategory.PRIVILEGE_ESCALATION,
})


def default_socket_path() -> Path:
    """Resolve the owner-only Unix socket path (prefers $XDG_RUNTIME_DIR)."""
    override = os.environ.get("JARVIS_HUD_SOCKET", "").strip()
    if override:
        return Path(override)
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime_dir and Path(runtime_dir).is_dir():
        return Path(runtime_dir) / "jarvis-hud.sock"
    return PROJECT_ROOT / "config" / "jarvis-hud.sock"


class AlreadyRunningError(RuntimeError):
    """Raised when another live J.A.R.V.I.S. HUD server already owns the socket."""


def _read_lock_metadata(lock_path: Path) -> dict[str, Any]:
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def probe_existing_server(socket_path: str | Path, *, timeout: float = 0.5) -> dict[str, Any] | None:
    """Return `pong` payload if a live server accepts connections on `socket_path`, else None."""
    path = Path(socket_path)
    if not path.exists() or path.is_symlink():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(path))
            sock.sendall(encode_message("ping", request_id="probe"))
            buf = bytearray()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                while b"\n" in buf:
                    line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if msg.get("type") == "pong":
                        return msg
            return {"type": "alive"}
    except OSError:
        return None


class HudInstanceLock:
    """OS-level advisory lock (`fcntl.flock`) enforcing one live HUD server per socket.

    Lockfiles are intentionally NOT unlinked on release so concurrent launchers
    always contend on the exact same inode.
    """

    def __init__(self, socket_path: str | Path) -> None:
        self.socket_path = Path(socket_path)
        self.lock_path = self.socket_path.with_name(f"{self.socket_path.name}.lock")
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        if self._fd is not None:
            return
        if self.lock_path.is_symlink():
            raise RuntimeError(f"Refusing to lock over symlink: {self.lock_path}")
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(self.lock_path), flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            meta = _read_lock_metadata(self.lock_path)
            owner_pid = meta.get("pid", "unknown")
            raise AlreadyRunningError(
                f"Another J.A.R.V.I.S. HUD server (pid={owner_pid}) already owns "
                f"{self.socket_path}. Refusing to overwrite its socket."
            ) from exc
        except Exception:
            os.close(fd)
            raise

        self._fd = fd
        meta = json.dumps(
            {"pid": os.getpid(), "socket": str(self.socket_path), "started_at": time.time()}
        ).encode("utf-8")
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, meta)
        except OSError:
            pass

    def release(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        try:
            os.ftruncate(fd, 0)
        except OSError:
            pass
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def _risk_level(category: ActionCategory) -> str:
    if category in _HIGH_RISK_CATEGORIES:
        return "high"
    if category in (ActionCategory.WINDOW_DESTRUCTIVE, ActionCategory.CLIPBOARD):
        return "medium"
    return "low"


@dataclass
class PendingApproval:
    """Tracks one live approval request awaiting explicit user decision in the HUD."""

    request_id: str
    action: str
    category: str
    risk_level: str
    reason: str
    target: str
    details: str
    created_at: float = field(default_factory=time.time)
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "action": self.action,
            "category": self.category,
            "risk_level": self.risk_level,
            "reason": self.reason,
            "target": self.target,
            "details": self.details,
            "created_at": self.created_at,
        }


class HudBridgeService:
    """Mediates HUD events and commands against the real J.A.R.V.I.S. runtime."""

    def __init__(
        self,
        orchestrator: JarvisOrchestrator,
        *,
        runtime_config: RuntimeConfig | None = None,
        voice_config: VoiceConfig | None = None,
        voice_session: VoiceSession | None = None,
        wake_listener: WakeWordListener | None = None,
        pipecat_runtime: Any = None,
        task_runner: Any = None,
        skill_registry: Any = None,
        delegator: Any = None,
        scheduler: Any = None,
        monitor_engine: Any = None,
        conversation_tracker: Any = None,
        memory_store: MemoryStore | None = None,
        audit_store: AuditStore | None = None,
        approval_timeout_seconds: float = 120.0,
        broadcast_fn: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.runtime_config = runtime_config or RuntimeConfig()
        self.voice_config = voice_config or VoiceConfig()
        self.voice_session = voice_session
        self.wake_listener = wake_listener
        self.pipecat_runtime = pipecat_runtime
        self.task_runner = task_runner
        self.skill_registry = skill_registry
        self.delegator = delegator
        self.scheduler = scheduler
        self.monitor_engine = monitor_engine
        self.conversation_tracker = conversation_tracker
        self.memory_store = memory_store or orchestrator.memory_store
        self.audit_store = audit_store or orchestrator.dispatcher.audit_store
        self.approval_timeout_seconds = max(1.0, float(approval_timeout_seconds))
        self._broadcast_fn = broadcast_fn

        self._lock = threading.Lock()
        self._pending_approvals: dict[str, PendingApproval] = {}
        self._conversation: list[dict[str, Any]] = []
        self._recent_activity: list[dict[str, Any]] = []
        self._voice_state: str = VoiceState.IDLE.value
        self._voice_detail: str = ""
        self._last_transcript: str = ""
        self._assistant_state: str = "idle"
        self._hud_visible: bool = False
        self._busy = False
        self._cancel_requested = threading.Event()

    def set_broadcast(self, fn: Callable[[str, dict[str, Any]], None]) -> None:
        self._broadcast_fn = fn

    def set_task_runner(self, runner: Any) -> None:
        self.task_runner = runner
        if runner is not None and hasattr(runner, "set_update_callback"):
            runner.set_update_callback(self.on_task_update)

    def set_skill_registry(self, skill_registry: Any) -> None:
        self.skill_registry = skill_registry

    def set_delegator(self, delegator: Any) -> None:
        self.delegator = delegator
        if delegator is not None and hasattr(delegator, "set_event_callback"):
            delegator.set_event_callback(self.on_specialist_event)

    def set_scheduler(self, scheduler: Any) -> None:
        self.scheduler = scheduler

    def set_monitor_engine(self, engine: Any) -> None:
        self.monitor_engine = engine
        if engine is not None and hasattr(engine, "set_update_callback"):
            engine.set_update_callback(self.on_monitor_update)

    def on_monitor_update(self, payload: dict[str, Any]) -> None:
        self._emit(
            "monitors_updated",
            {
                "monitors": payload.get("monitors", self._safe_list_monitors()),
                "events": payload.get("events", self._safe_list_monitor_events()),
                "kind": payload.get("kind", "updated"),
            },
        )

    def on_notification(self, notif: dict[str, Any]) -> None:
        self._emit("notification", {"notification": notif})
        sev = str(notif.get("severity") or "info")
        kind = "error" if sev == "critical" else ("warn" if sev == "warning" else "info")
        self._add_activity(f"[{sev.upper()}] {str(notif.get('title') or '')[:44]}", kind)

    def _safe_list_monitors(self) -> list[dict[str, Any]]:
        if self.monitor_engine is None:
            return []
        try:
            return [m.to_dict() for m in self.monitor_engine.list_monitors()]
        except Exception:
            return []

    def _safe_list_monitor_events(self, limit: int = 30) -> list[dict[str, Any]]:
        if self.monitor_engine is None:
            return []
        try:
            return [e.to_dict() for e in self.monitor_engine.store.list_events(limit=limit)]
        except Exception:
            return []

    def _safe_list_notifications(self, limit: int = 25) -> list[dict[str, Any]]:
        if self.monitor_engine is None:
            return []
        try:
            return [n.to_dict() for n in self.monitor_engine.store.list_notifications(limit=limit)]
        except Exception:
            return []

    def on_schedules_update(self, schedules: list[dict[str, Any]]) -> None:
        self._emit("schedules_updated", {"schedules": schedules})

    def on_specialist_event(self, payload: dict[str, Any]) -> None:
        ev = str(payload.get("event") or "updated")
        spec = str(payload.get("specialist") or "specialist")
        status = str(payload.get("status") or ev)
        self._emit(
            "specialist_updated",
            {"event": payload, "specialists": self._safe_list_specialists()},
        )
        if ev == "finished":
            self._add_activity(
                f"Specialist {spec}: {status}",
                "ok" if payload.get("ok") else "warn",
            )

    def _safe_list_schedules(self) -> list[dict[str, Any]]:
        if self.scheduler is None:
            return []
        try:
            return [s.to_dict() for s in self.scheduler.list_schedules()]
        except Exception:
            return []

    def _safe_list_skills(self) -> list[dict[str, Any]]:
        if self.skill_registry is None:
            return []
        try:
            return [m.to_dict() for m in self.skill_registry.list_skills()]
        except Exception:
            return []

    def _safe_list_specialists(self) -> list[dict[str, Any]]:
        if self.delegator is None:
            return []
        try:
            return list(self.delegator.list_profiles())
        except Exception:
            return []

    def on_task_update(self, task: Any) -> None:
        """Broadcast background agent task progress to connected HUD clients."""
        payload = task.brief() if hasattr(task, "brief") else {}
        if self.conversation_tracker is not None and payload.get("task_id"):
            self.conversation_tracker.update_task_state(
                str(payload["task_id"]),
                goal=str(payload.get("goal") or ""),
                status=str(payload.get("status") or ""),
            )
        self._emit("task_updated", {"task": payload, "tasks": self._safe_list_tasks()})
        if payload.get("status") in ("completed", "failed", "cancelled", "timed_out"):
            self._add_activity(
                f"Task {payload.get('task_id')}: {payload.get('status')}",
                "ok" if payload.get("status") == "completed" else "warn",
            )

    def _safe_list_tasks(self, *, include_finished: bool = True, limit: int = 20) -> list[dict[str, Any]]:
        if self.task_runner is None:
            return []
        try:
            return [t.brief() for t in self.task_runner.list_tasks(include_finished=include_finished, limit=limit)]
        except Exception:
            return []

    def _emit(self, msg_type: str, payload: dict[str, Any]) -> None:
        if self._broadcast_fn is not None:
            self._broadcast_fn(msg_type, payload)

    def _add_activity(self, label: str, kind: str = "info") -> None:
        item = {"ts": round(time.time(), 1), "label": label, "kind": kind}
        with self._lock:
            self._recent_activity.insert(0, item)
            del self._recent_activity[12:]

    def _set_assistant_state(self, state: str, detail: str = "") -> None:
        with self._lock:
            self._assistant_state = state
        self._emit("state", {"assistant_state": state, "detail": detail})

    def on_voice_state(self, state: VoiceState, detail: str = "") -> None:
        """Callback suitable for `VoiceSession(on_state=bridge.on_voice_state)`."""
        mic_on = self.wake_listener.mic_enabled if self.wake_listener is not None else False
        wake_on = bool(
            self.wake_listener is not None
            and self.wake_listener.mic_enabled
            and self.voice_config.wake_word_engine == "openwakeword"
        )
        with self._lock:
            self._voice_state = state.value
            self._voice_detail = detail
        self._emit(
            "voice_state",
            {
                "voice_state": state.value,
                "detail": detail,
                "mic_enabled": mic_on,
                "wake_active": wake_on,
            },
        )
        mapped = {
            VoiceState.IDLE: "idle",
            VoiceState.LISTENING: "listening",
            VoiceState.TRANSCRIBING: "transcribing",
            VoiceState.THINKING: "thinking",
            VoiceState.SPEAKING: "speaking",
            VoiceState.INTERRUPTED: "idle",
            VoiceState.ERROR: "error",
            VoiceState.STOPPED: "idle",
        }.get(state, "idle")
        self._set_assistant_state(mapped, detail)

    def on_amplitude(self, level: float) -> None:
        """Broadcast throttled microphone/TTS amplitude (0.0..1.0) to the Orb & HUD."""
        self._emit("amplitude", {"level": round(max(0.0, min(1.0, float(level))), 3)})

    def on_pipecat_state(self, state: str, detail: str = "") -> None:
        """Receive live state updates from PipecatVoiceRuntime."""
        mic_on = self.pipecat_runtime.mic_enabled if self.pipecat_runtime is not None else False
        wake_on = self.pipecat_runtime.wake_active if self.pipecat_runtime is not None else False
        with self._lock:
            self._voice_state = state
            self._voice_detail = detail
        self._emit(
            "voice_state",
            {
                "voice_state": state,
                "detail": detail,
                "mic_enabled": mic_on,
                "wake_active": wake_on,
            },
        )
        self._set_assistant_state(state, detail)

    def on_partial_transcript(self, text: str) -> None:
        """Emit live interim transcript while the user is still speaking."""
        with self._lock:
            self._last_transcript = text
        self._emit("transcript", {"text": text, "partial": True})

    def on_final_transcript(self, text: str) -> None:
        """Append finalized user speech transcript to HUD conversation."""
        with self._lock:
            self._last_transcript = text
            self._conversation.append({"role": "user", "text": text, "source": "voice"})
        if self.conversation_tracker is not None:
            self.conversation_tracker.record_turn("user", text, source="voice")
        self._emit("transcript", {"text": text, "partial": False})
        self._emit("chat_append", {"role": "user", "text": text, "source": "voice"})

    def on_assistant_voice_text(self, text: str) -> None:
        """Append streamed assistant reply text to HUD conversation."""
        with self._lock:
            self._conversation.append({"role": "assistant", "text": text, "source": "voice"})
        if self.conversation_tracker is not None:
            self.conversation_tracker.record_turn("assistant", text, source="voice")
        self._emit(
            "chat_append",
            {"role": "assistant", "text": text, "source": "voice"},
        )
        self._emit("audit_updated", {"audit": self._safe_list_audit(limit=25)})

    def on_voice_turn(self, transcript: str, reply: str) -> None:
        """Append completed wake-word/voice turn to HUD conversation."""
        if transcript:
            with self._lock:
                self._last_transcript = transcript
                self._conversation.append({"role": "user", "text": transcript, "source": "voice"})
            self._emit("transcript", {"text": transcript})
            self._emit("chat_append", {"role": "user", "text": transcript, "source": "voice"})
        if reply:
            with self._lock:
                self._conversation.append({"role": "assistant", "text": reply, "source": "voice"})
            self._emit("chat_append", {"role": "assistant", "text": reply, "source": "voice"})
        self._emit("audit_updated", {"audit": self._safe_list_audit(limit=25)})

    def make_approval_handler(self) -> ApprovalHandler:
        """Build an ApprovalHandler that displays visual cards and waits explicitly."""

        def _handle(request: PermissionRequest, outcome: PolicyOutcome) -> bool:
            req_id = uuid.uuid4().hex[:12]
            target = str(request.args.get("address") or request.args.get("name") or "")
            sanitized_args = str(sanitize_for_audit(request.args)) if request.args else "{}"
            pending = PendingApproval(
                request_id=req_id,
                action=request.action,
                category=outcome.category.value,
                risk_level=_risk_level(outcome.category),
                reason=outcome.reason,
                target=target,
                details=sanitized_args,
            )
            with self._lock:
                self._pending_approvals[req_id] = pending

            self._add_activity(f"Approval requested: {request.action}", "approval")
            self._emit("approval_request", pending.to_dict())
            if self.task_runner is not None and hasattr(self.task_runner, "notify_approval_waiting"):
                self.task_runner.notify_approval_waiting(True, detail=f"Waiting for approval: {request.action}")

            resolved = pending.event.wait(timeout=self.approval_timeout_seconds)
            with self._lock:
                self._pending_approvals.pop(req_id, None)
            if self.task_runner is not None and hasattr(self.task_runner, "notify_approval_waiting"):
                self.task_runner.notify_approval_waiting(False, detail=f"Approval resolved for {request.action}")

            approved = bool(resolved and pending.approved)
            reason = (
                "User approved via HUD."
                if approved
                else ("Approval timed out (denied by default)." if not resolved else "User denied via HUD.")
            )
            if self.audit_store is not None:
                self.audit_store.record_safely(
                    tool_name=request.action,
                    action_name=request.action,
                    category=outcome.category.value,
                    target=target,
                    approval_status="approved" if approved else "declined",
                    status=AuditStatus.APPROVED if approved else AuditStatus.DECLINED,
                    summary=reason,
                    failure_reason=None if approved else reason,
                    metadata={"args": request.args},
                )
            self._emit(
                "approval_resolved",
                {"request_id": req_id, "approved": approved, "reason": reason},
            )
            self._add_activity(
                f"{'Approved' if approved else 'Denied'}: {request.action}",
                "ok" if approved else "warn",
            )
            return approved

        return _handle

    def deny_all_pending_approvals(self, reason: str = "HUD client disconnected.") -> None:
        """Fail closed: deny every pending approval if the HUD disconnects."""
        with self._lock:
            items = list(self._pending_approvals.values())
        for pending in items:
            pending.approved = False
            pending.event.set()
        if items:
            self._add_activity(f"Denied {len(items)} pending approval(s): {reason}", "warn")

    def voice_status(self) -> dict[str, Any]:
        if self.pipecat_runtime is not None:
            st = self.pipecat_runtime.status_dict()
            modes = st.get("modes") or {}
            diag = st.get("diagnostics") if isinstance(st.get("diagnostics"), dict) else {}
            notes: list[str] = []
            if st.get("error"):
                notes.append(str(st["error"]))
            return {
                "engine": "pipecat",
                "voice_state": self._voice_state,
                "detail": self._voice_detail,
                "stt_engine": modes.get("stt", "auto"),
                "tts_engine": modes.get("tts", "auto"),
                "wake_word_engine": "openwakeword" if self.pipecat_runtime.config.wake_enabled else "ptt",
                "last_transcript": self._last_transcript,
                "mic_enabled": bool(st.get("mic_enabled")),
                "wake_active": bool(st.get("wake_active")),
                "last_latency_ms": st.get("last_latency_ms"),
                "diagnostics": diag,
                "ready": True,
                "notes": notes,
            }

        missing_notes: list[str] = []
        if self.voice_config.stt_engine == "mock":
            missing_notes.append("STT is in mock mode (set JARVIS_STT_ENGINE=faster_whisper).")
        if self.voice_config.tts_engine == "mock":
            missing_notes.append("TTS is in mock mode (set JARVIS_TTS_ENGINE=piper or elevenlabs).")
        if self.voice_session is None:
            missing_notes.append("No live audio session attached.")
        mic_on = self.wake_listener.mic_enabled if self.wake_listener is not None else False
        wake_on = bool(
            self.wake_listener is not None
            and self.wake_listener.mic_enabled
            and self.voice_config.wake_word_engine == "openwakeword"
        )
        diag = (
            self.wake_listener.diagnostics()
            if self.wake_listener is not None and hasattr(self.wake_listener, "diagnostics")
            else {}
        )
        return {
            "voice_state": self._voice_state,
            "detail": self._voice_detail,
            "stt_engine": self.voice_config.stt_engine,
            "tts_engine": self.voice_config.tts_engine,
            "wake_word_engine": self.voice_config.wake_word_engine,
            "last_transcript": self._last_transcript,
            "mic_enabled": mic_on,
            "wake_active": wake_on,
            "diagnostics": diag,
            "ready": self.voice_session is not None and self.voice_config.stt_engine != "mock",
            "notes": missing_notes,
        }

    def voice_diagnostics(self) -> dict[str, Any]:
        """Return safe read-only voice & capture diagnostics for IPC inspection."""
        status = self.voice_status()
        return {
            "server_pid": os.getpid(),
            "assistant_state": self._assistant_state,
            "voice_state": status.get("voice_state"),
            "engine": status.get("engine", "legacy"),
            "stt_engine": status.get("stt_engine"),
            "tts_engine": status.get("tts_engine"),
            "wake_word_engine": status.get("wake_word_engine"),
            "mic_enabled": status.get("mic_enabled"),
            "wake_active": status.get("wake_active"),
            "ready": status.get("ready"),
            "last_latency_ms": status.get("last_latency_ms"),
            "notes": status.get("notes", []),
            "capture": status.get("diagnostics", {}),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            pending = [p.to_dict() for p in self._pending_approvals.values()]
            convo = list(self._conversation[-40:])
            activity = list(self._recent_activity)
            assistant_state = self._assistant_state
            hud_visible = self._hud_visible
        return {
            "connected": True,
            "server_pid": os.getpid(),
            "assistant_state": assistant_state,
            "hud_visible": hud_visible,
            "provider": self.orchestrator.provider.name,
            "model": self.orchestrator.provider.model,
            "provider_health": (
                self.orchestrator.provider.health()
                if hasattr(self.orchestrator.provider, "health")
                else {"active_provider": self.orchestrator.provider.name, "active_model": self.orchestrator.provider.model}
            ),
            "tools_count": len(self.orchestrator.registry),
            "voice": self.voice_status(),
            "conversation": convo,
            "recent_activity": activity,
            "pending_approvals": pending,
            "memories": self._safe_list_memories(limit=25),
            "audit": self._safe_list_audit(limit=25),
            "tasks": self._safe_list_tasks(limit=20),
            "schedules": self._safe_list_schedules(),
            "skills": self._safe_list_skills(),
            "specialists": self._safe_list_specialists(),
            "monitors": self._safe_list_monitors(),
            "monitor_events": self._safe_list_monitor_events(limit=30),
            "notifications": self._safe_list_notifications(limit=25),
            "vision_mode": "cloud+local" if self.runtime_config.cloud_vision_consent else "local_only",
            "voice_notifications_enabled": bool(self.runtime_config.voice_notifications_enabled),
            "conversation_active": bool(assistant_state in ("listening", "transcribing", "thinking", "speaking")),
            "conversation_context": self.conversation_tracker.snapshot() if self.conversation_tracker is not None else {},
            "capabilities": (
                self.orchestrator.system.capability_manifest()
                if hasattr(self.orchestrator, "system") and hasattr(self.orchestrator.system, "capability_manifest")
                else {
                    "tools_total": len(self.orchestrator.registry),
                    "skills": [s.get("name") for s in self._safe_list_skills()],
                    "specialists": [p.get("name") for p in self._safe_list_specialists()],
                    "monitors_count": len(self._safe_list_monitors()),
                }
            ),
        }

    def _safe_list_memories(
        self,
        *,
        query: str = "",
        category: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        if self.memory_store is None:
            return []
        try:
            records = (
                self.memory_store.search(query, category=category or None, limit=limit)
                if (query or category)
                else self.memory_store.list_memories(limit=limit)
            )
            return [r.to_dict() for r in records]
        except (sqlite3.Error, ValueError, OSError):
            return []

    def _safe_list_audit(
        self,
        *,
        limit: int = 25,
        status: str | None = None,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        if self.audit_store is None:
            return []
        try:
            return [
                e.to_dict()
                for e in self.audit_store.recent(
                    limit=limit,
                    status=status or None,
                    action=action or None,
                )
            ]
        except (sqlite3.Error, OSError):
            return []

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Handle one validated client IPC command and return a response payload."""
        mtype = msg["type"]
        if mtype == "ping":
            return {"type": "pong", "ts": time.time(), "server_pid": os.getpid()}

        if mtype == "get_state":
            return {"type": "state_snapshot", **self.snapshot()}

        if mtype == "get_voice_diagnostics":
            return {"type": "voice_diagnostics", **self.voice_diagnostics()}

        if mtype == "hud_toggle":
            with self._lock:
                self._hud_visible = bool(msg["visible"]) if "visible" in msg else not self._hud_visible
                vis = self._hud_visible
            self._emit("hud_visibility", {"visible": vis})
            return {"type": "ok", "hud_visible": vis}

        if mtype == "approval_respond":
            req_id = msg["request_id"]
            approved = bool(msg["approved"])
            with self._lock:
                pending = self._pending_approvals.get(req_id)
            if pending is None:
                return {"type": "error", "error": f"Unknown or expired approval request '{req_id}'."}
            pending.approved = approved
            pending.event.set()
            return {"type": "ok", "request_id": req_id, "approved": approved}

        if mtype == "interrupt":
            self._cancel_requested.set()
            if self.pipecat_runtime is not None:
                self.pipecat_runtime.interrupt()
            elif self.voice_session is not None:
                self.voice_session.interrupt()
            # Keep unrelated background AsyncTaskRunner tasks running!
            self._set_assistant_state("interrupted", "Interrupted — listening for new request")
            self._add_activity("Response interrupted by user", "warn")
            return {"type": "ok", "interrupted": True}

        if mtype == "voice_stop_speaking":
            if self.pipecat_runtime is not None:
                self.pipecat_runtime.interrupt()
            elif self.voice_session is not None:
                self.voice_session.interrupt()
            self._set_assistant_state("idle", "Speech stopped")
            return {"type": "ok", "stopped": True}

        if mtype in ("voice_start", "voice_ptt"):
            return self._handle_voice_trigger(mtype)

        if mtype == "voice_stop":
            if self.pipecat_runtime is not None:
                self.pipecat_runtime.set_mic_enabled(False)
                return {"type": "ok", "voice_state": "idle", "mic_enabled": False}
            if self.wake_listener is not None:
                self.wake_listener.pause()
            if self.voice_session is not None:
                self.voice_session.interrupt()
            self.on_voice_state(VoiceState.IDLE, "Microphone disabled")
            return {"type": "ok", "voice_state": "idle", "mic_enabled": False}

        if mtype == "memory_list":
            return {
                "type": "memory_updated",
                "memories": self._safe_list_memories(
                    category=msg.get("category"),
                    limit=int(msg.get("limit", 30)),
                ),
            }

        if mtype == "memory_search":
            return {
                "type": "memory_updated",
                "memories": self._safe_list_memories(
                    query=str(msg.get("query") or ""),
                    category=msg.get("category"),
                    limit=int(msg.get("limit", 30)),
                ),
            }

        if mtype == "memory_save":
            if self.memory_store is None:
                return {"type": "error", "error": "Memory store is disabled."}
            try:
                rec = self.memory_store.add(
                    msg["content"],
                    category=msg.get("category") or "explicit",
                    tags=msg.get("tags") or (),
                    project=str(msg.get("project") or self.runtime_config.memory_project),
                    importance=int(msg.get("importance", 3)),
                    source="hud_explicit",
                )
            except (MemorySecurityError, ValueError, sqlite3.Error, OSError) as exc:
                self._add_activity("Memory save rejected", "warn")
                return {"type": "error", "error": str(exc)}
            self._add_activity(f"Saved memory #{rec.id}", "ok")
            mems = self._safe_list_memories(limit=30)
            self._emit("memory_updated", {"memories": mems})
            return {"type": "memory_saved", "record": rec.to_dict(), "memories": mems}

        if mtype == "memory_delete":
            if self.memory_store is None:
                return {"type": "error", "error": "Memory store is disabled."}
            mem_id = int(msg["memory_id"])
            deleted = self.memory_store.delete(mem_id)
            if not deleted:
                return {"type": "error", "error": f"Memory #{mem_id} not found."}
            self._add_activity(f"Deleted memory #{mem_id}", "info")
            mems = self._safe_list_memories(limit=30)
            self._emit("memory_updated", {"memories": mems})
            return {"type": "memory_deleted", "memory_id": mem_id, "memories": mems}

        if mtype == "audit_recent":
            return {
                "type": "audit_updated",
                "audit": self._safe_list_audit(
                    limit=max(1, min(100, int(msg.get("limit", 25)))),
                    status=msg.get("status"),
                    action=msg.get("action"),
                ),
            }

        if mtype == "send_message":
            text = msg["text"].strip()
            return self._handle_send_message(text)

        if mtype == "task_list":
            include_fin = bool(msg.get("include_finished", True))
            return {
                "type": "tasks_updated",
                "tasks": self._safe_list_tasks(include_finished=include_fin, limit=int(msg.get("limit", 20))),
            }

        if mtype == "task_status":
            if self.task_runner is None:
                return {"type": "error", "error": "Task runner is not initialized."}
            tid = msg.get("task_id")
            task = self.task_runner.get_task(tid) if tid else self.task_runner.latest_task()
            if task is None:
                return {"type": "error", "error": f"Task '{tid}' not found." if tid else "No tasks recorded."}
            return {
                "type": "task_detail",
                "task": task.to_dict(),
                "spoken_summary": self.task_runner.spoken_status_summary(task.task_id),
            }

        if mtype == "task_start":
            if self.task_runner is None:
                return {"type": "error", "error": "Task runner is not initialized."}
            task = self.task_runner.submit(str(msg["goal"]).strip())
            self._add_activity(f"Started background task {task.task_id}", "info")
            return {"type": "task_started", "task": task.brief()}

        if mtype == "task_cancel":
            if self.task_runner is None:
                return {"type": "error", "error": "Task runner is not initialized."}
            task = self.task_runner.cancel_task(msg.get("task_id"))
            if task is None:
                return {"type": "error", "error": "No matching active task to cancel."}
            return {"type": "task_cancelled", "task": task.brief()}

        if mtype == "task_pause":
            if self.task_runner is None:
                return {"type": "error", "error": "Task runner is not initialized."}
            task = self.task_runner.pause_task(msg.get("task_id"))
            if task is None:
                return {"type": "error", "error": "No matching active task to pause."}
            return {"type": "tasks_updated", "tasks": self._safe_list_tasks()}

        if mtype == "task_retry":
            if self.task_runner is None:
                return {"type": "error", "error": "Task runner is not initialized."}
            task = self.task_runner.retry_task(msg.get("task_id"))
            if task is None:
                return {"type": "error", "error": "No task found to retry."}
            return {"type": "task_started", "task": task.brief()}

        if mtype == "task_continue":
            if self.task_runner is None:
                return {"type": "error", "error": "Task runner is not initialized."}
            task = self.task_runner.resume_task(
                msg.get("task_id"),
                instruction=str(msg.get("instruction") or ""),
            )
            if task is None:
                return {"type": "error", "error": "No previous task found to continue."}
            return {"type": "task_started", "task": task.brief()}

        if mtype == "schedule_list":
            return {"type": "schedules_updated", "schedules": self._safe_list_schedules()}

        if mtype == "schedule_cancel":
            if self.scheduler is None:
                return {"type": "error", "error": "Scheduler is not initialized."}
            sid = str(msg["schedule_id"]).strip()
            cancelled = bool(self.scheduler.cancel(sid))
            if not cancelled:
                return {"type": "error", "error": f"Active schedule '{sid}' not found."}
            self._add_activity(f"Cancelled schedule {sid}", "warn")
            scheds = self._safe_list_schedules()
            self._emit("schedules_updated", {"schedules": scheds})
            return {"type": "schedule_cancelled", "schedule_id": sid, "schedules": scheds}

        if mtype == "skill_list":
            return {
                "type": "skill_list",
                "skills": self._safe_list_skills(),
                "duplicates": list(getattr(self.skill_registry, "duplicates", ())),
                "errors": list(getattr(self.skill_registry, "errors", ())),
            }

        if mtype == "specialist_list":
            recent = (
                self.delegator.recent_delegations(limit=10)
                if self.delegator is not None and hasattr(self.delegator, "recent_delegations")
                else []
            )
            return {
                "type": "specialist_list",
                "specialists": self._safe_list_specialists(),
                "recent": recent,
            }

        if mtype == "monitor_list":
            return {
                "type": "monitors_updated",
                "monitors": self._safe_list_monitors(),
                "events": self._safe_list_monitor_events(limit=30),
            }

        if mtype == "monitor_inspect":
            if self.monitor_engine is None:
                return {"type": "error", "error": "Monitor engine is not initialized."}
            detail = self.monitor_engine.inspect_monitor(str(msg["monitor_id"]))
            if detail is None:
                return {"type": "error", "error": "Monitor not found."}
            return {"type": "monitor_detail", "monitor": detail}

        if mtype in ("monitor_pause", "monitor_resume"):
            if self.monitor_engine is None:
                return {"type": "error", "error": "Monitor engine is not initialized."}
            mid = str(msg["monitor_id"])
            rec = (
                self.monitor_engine.pause_monitor(mid)
                if mtype == "monitor_pause"
                else self.monitor_engine.resume_monitor(mid)
            )
            if rec is None:
                return {"type": "error", "error": "Monitor not found."}
            return {
                "type": "monitors_updated",
                "monitors": self._safe_list_monitors(),
                "events": self._safe_list_monitor_events(limit=30),
            }

        if mtype == "monitor_run_now":
            if self.monitor_engine is None:
                return {"type": "error", "error": "Monitor engine is not initialized."}
            res = self.monitor_engine.run_now(str(msg["monitor_id"]))
            return {
                "type": "monitors_updated",
                "result": res,
                "monitors": self._safe_list_monitors(),
                "events": self._safe_list_monitor_events(limit=30),
            }

        if mtype == "monitor_events":
            return {
                "type": "monitors_updated",
                "monitors": self._safe_list_monitors(),
                "events": self._safe_list_monitor_events(limit=int(msg.get("limit", 30))),
            }

        if mtype == "notification_list":
            return {
                "type": "notifications_updated",
                "notifications": self._safe_list_notifications(limit=int(msg.get("limit", 25))),
            }

        return {"type": "error", "error": f"Unhandled message type '{mtype}'."}

    def _handle_voice_trigger(self, trigger_type: str) -> dict[str, Any]:
        if self.pipecat_runtime is not None:
            if trigger_type == "voice_start":
                ok = self.pipecat_runtime.start(enable_mic=True)
                if not ok:
                    err = self.pipecat_runtime.status_dict().get("error") or "Pipecat startup failed."
                    return {"type": "error", "error": str(err)}
                self._add_activity("Microphone enabled (Pipecat wake standby)", "ok")
                return {"type": "ok", "voice_triggered": trigger_type, "mic_enabled": True}
            self.pipecat_runtime.trigger_ptt()
            self._add_activity("Push-to-talk triggered (Pipecat)", "info")
            return {"type": "ok", "voice_triggered": trigger_type, "mic_enabled": True}

        if self.voice_session is None:
            note = (
                "Voice hardware session is not attached because STT/TTS are set to 'mock'. "
                "Set JARVIS_STT_ENGINE=faster_whisper, JARVIS_TTS_ENGINE=piper, and "
                "JARVIS_WAKE_ENGINE=openwakeword in .env, then restart launch-hud.fish."
            )
            self._emit("voice_state", {"voice_state": "error", "detail": note, "mic_enabled": False, "wake_active": False})
            self._add_activity("Voice unavailable (no live session)", "warn")
            return {"type": "error", "error": note}

        if trigger_type == "voice_start" and self.wake_listener is not None:
            self.wake_listener.resume()
            self._add_activity("Microphone enabled (wake word listening)", "ok")
            return {"type": "ok", "voice_triggered": trigger_type, "mic_enabled": True}

        if trigger_type == "voice_ptt" and self.wake_listener is not None:
            self.wake_listener.trigger_ptt()
            self._add_activity("Push-to-talk triggered", "info")
            return {"type": "ok", "voice_triggered": trigger_type}

        def _worker() -> None:
            outcome = self.voice_session.run_turn()  # type: ignore[union-attr]
            if outcome.transcript:
                with self._lock:
                    self._last_transcript = outcome.transcript
                    self._conversation.append({"role": "user", "text": outcome.transcript, "source": "voice"})
                self._emit("transcript", {"text": outcome.transcript})
                self._emit("chat_append", {"role": "user", "text": outcome.transcript, "source": "voice"})
            if outcome.reply:
                with self._lock:
                    self._conversation.append({"role": "assistant", "text": outcome.reply, "source": "voice"})
                self._emit("chat_append", {"role": "assistant", "text": outcome.reply, "source": "voice"})
            if outcome.error:
                self._emit("error", {"error": outcome.error})
            self._emit("audit_updated", {"audit": self._safe_list_audit(limit=25)})

        threading.Thread(target=_worker, name=f"jarvis-{trigger_type}", daemon=True).start()
        return {"type": "ok", "voice_triggered": trigger_type}

    def _handle_send_message(self, text: str) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"type": "error", "error": "Assistant is busy processing a turn. Interrupt first."}
            self._busy = True
            self._cancel_requested.clear()
            self._conversation.append({"role": "user", "text": text, "source": "text"})

        self._emit("chat_append", {"role": "user", "text": text, "source": "text"})
        self._set_assistant_state("thinking", "Processing request...")
        self._add_activity(f"Prompt: {text[:48]}", "info")

        def _run_turn() -> None:
            try:
                result = self.orchestrator.handle_user_message(text)
                if self._cancel_requested.is_set():
                    self._set_assistant_state("idle", "Cancelled")
                    return
                with self._lock:
                    self._conversation.append({
                        "role": "assistant",
                        "text": result.reply,
                        "provider": result.provider,
                        "model": result.model,
                        "status": result.stopped_reason,
                    })
                self._emit(
                    "chat_append",
                    {
                        "role": "assistant",
                        "text": result.reply,
                        "provider": result.provider,
                        "model": result.model,
                        "status": result.stopped_reason,
                    },
                )
                if result.stopped_reason == "provider_error":
                    self._set_assistant_state("error", result.error or "Provider error")
                    self._add_activity("Provider error", "error")
                else:
                    self._set_assistant_state("idle", "Ready")
                    self._add_activity(f"Reply ({result.steps_used} step(s))", "ok")
                self._emit("audit_updated", {"audit": self._safe_list_audit(limit=25)})
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.error("HUD turn error: %s", exc)
                self._set_assistant_state("error", str(exc))
                self._emit("error", {"error": str(exc)})
            finally:
                with self._lock:
                    self._busy = False

        threading.Thread(target=_run_turn, name="jarvis-hud-turn", daemon=True).start()
        return {"type": "accepted", "text": text}


class HudSocketServer:
    """Owner-only (0600) Unix-domain socket server speaking NDJSON to the HUD."""

    def __init__(
        self,
        service: HudBridgeService,
        socket_path: str | Path | None = None,
        instance_lock: HudInstanceLock | None = None,
    ) -> None:
        self.service = service
        self.socket_path = Path(socket_path) if socket_path else default_socket_path()
        self._lock = instance_lock or HudInstanceLock(self.socket_path)
        self._owns_lock = False
        self._owns_socket = False
        self._server_sock: socket.socket | None = None
        self._clients_lock = threading.Lock()
        self._clients: set[socket.socket] = set()
        self._stop_event = threading.Event()
        self._accept_thread: threading.Thread | None = None
        self.service.set_broadcast(self.broadcast)

    def start(self) -> Path:
        if self.socket_path.is_symlink():
            raise RuntimeError(f"Refusing to bind Unix socket over symlink: {self.socket_path}")
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)

        # Acquire OS-level exclusive lock BEFORE touching any socket file.
        if not self._lock.held:
            self._lock.acquire()
            self._owns_lock = True

        # Defensive check against an older pre-lock server still bound to the socket.
        if self.socket_path.exists():
            alive = probe_existing_server(self.socket_path, timeout=0.35)
            if alive is not None:
                if self._owns_lock:
                    self._lock.release()
                    self._owns_lock = False
                pid = alive.get("server_pid", "unknown")
                raise AlreadyRunningError(
                    f"Another live J.A.R.V.I.S. HUD server (pid={pid}) already listens on "
                    f"{self.socket_path}. Refusing to unlink or overwrite it."
                )
            # Only unlink after confirming the lock is ours and the socket is genuinely stale.
            self.socket_path.unlink(missing_ok=True)

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try:
            sock.bind(str(self.socket_path))
        except Exception:
            sock.close()
            if self._owns_lock:
                self._lock.release()
                self._owns_lock = False
            raise
        finally:
            os.umask(old_umask)
        os.chmod(self.socket_path, 0o600)
        sock.listen(MAX_CLIENTS)
        sock.settimeout(0.25)

        self._owns_socket = True
        self._server_sock = sock
        self._stop_event.clear()
        self._accept_thread = threading.Thread(target=self._accept_loop, name="jarvis-hud-accept", daemon=True)
        self._accept_thread.start()
        return self.socket_path

    def stop(self) -> None:
        self._stop_event.set()
        self.service.deny_all_pending_approvals("HUD server shutting down.")
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        with self._clients_lock:
            clients = list(self._clients)
            self._clients.clear()
        for conn in clients:
            try:
                conn.close()
            except OSError:
                pass
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=1.5)
            self._accept_thread = None
        if self._owns_socket and self.socket_path.exists() and not self.socket_path.is_symlink():
            self.socket_path.unlink(missing_ok=True)
        self._owns_socket = False
        if self._owns_lock:
            self._lock.release()
            self._owns_lock = False

    def broadcast(self, msg_type: str, payload: dict[str, Any]) -> None:
        try:
            frame = encode_message(msg_type, payload)
        except ProtocolError as exc:
            logger.warning("Dropping oversized broadcast: %s", exc)
            return
        with self._clients_lock:
            clients = list(self._clients)
        dead: list[socket.socket] = []
        for conn in clients:
            try:
                conn.sendall(frame)
            except OSError:
                dead.append(conn)
        if dead:
            with self._clients_lock:
                for conn in dead:
                    self._clients.discard(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._clients_lock:
                if len(self._clients) >= MAX_CLIENTS:
                    conn.close()
                    continue
                self._clients.add(conn)
            threading.Thread(
                target=self._client_loop,
                args=(conn,),
                name="jarvis-hud-client",
                daemon=True,
            ).start()

    def _client_loop(self, conn: socket.socket) -> None:
        conn.settimeout(0.5)
        buf = bytearray()
        try:
            # Push initial snapshot upon connect.
            conn.sendall(encode_message("state_snapshot", self.service.snapshot()))
            while not self._stop_event.is_set():
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_MESSAGE_BYTES and b"\n" not in buf:
                    conn.sendall(encode_message("error", {"error": "Message too large."}))
                    break
                while b"\n" in buf:
                    line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    if not line.strip():
                        continue
                    try:
                        msg = parse_client_message(line)
                        reply = self.service.handle_message(msg)
                        req_id = msg.get("id")
                        reply_type = str(reply.pop("type", "ok"))
                        conn.sendall(encode_message(reply_type, reply, request_id=str(req_id) if req_id is not None else None))
                    except ProtocolError as exc:
                        conn.sendall(encode_message("error", {"error": str(exc)}))
        except OSError:
            pass
        finally:
            with self._clients_lock:
                self._clients.discard(conn)
                remaining = len(self._clients)
            try:
                conn.close()
            except OSError:
                pass
            if remaining == 0:
                self.service.deny_all_pending_approvals("Last HUD client disconnected.")
