"""Rich conversational context tracking separate from long-term MemoryStore.

Tracks recent turns, rolling summary of older evicted turns, active task IDs,
and recently referenced entities (files, URLs, windows, results) so follow-ups
like "that file", "the previous result", or "continue" resolve accurately
without inventing context when references are ambiguous.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

_FILE_RE = re.compile(r"(?:~/|/|\b[\w.-]+/)[\w./-]+\.(?:py|md|txt|json|yaml|yml|toml|pdf|docx|xlsx|csv|png|jpg|jpeg|qml|fish|sh|log)\b")
_URL_RE = re.compile(r"https?://[^\s)\]>'\"]+")
_FOLLOWUP_RE = re.compile(
    r"\b(that|those|this|it|its|same|again|previous|earlier|above|former|latter|also|too|what about|how about|why did)\b",
    re.IGNORECASE,
)
_CONTINUE_RE = re.compile(r"^\s*(continue|resume|keep going|go on|proceed|finish it|pick up)\b", re.IGNORECASE)
_CORRECTION_RE = re.compile(
    r"^\s*(?:no[,!.\s]|(?:actually|i meant|sorry|correction|not that|instead)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TurnRecord:
    role: str
    text: str
    source: str = "text"
    ts: float = field(default_factory=time.time)
    intent: str = "new"
    entities: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class ReferenceResolution:
    kind: str  # "file" | "url" | "task" | "result" | "none"
    resolved: str | None
    ambiguous: bool
    candidates: tuple[str, ...] = ()
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "resolved": self.resolved,
            "ambiguous": self.ambiguous,
            "candidates": list(self.candidates),
            "note": self.note,
        }


def extract_entities(text: str) -> dict[str, tuple[str, ...]]:
    files = tuple(dict.fromkeys(_FILE_RE.findall(text or "")))[:6]
    urls = tuple(dict.fromkeys(_URL_RE.findall(text or "")))[:6]
    return {"files": files, "urls": urls}


def classify_turn(text: str, *, has_prior_turns: bool) -> str:
    """Classify turn as 'continue', 'correction', 'followup', or 'new'."""
    if not has_prior_turns:
        return "new"
    cleaned = (text or "").strip()
    if _CONTINUE_RE.search(cleaned):
        return "continue"
    if _CORRECTION_RE.search(cleaned):
        return "correction"
    if _FOLLOWUP_RE.search(cleaned):
        return "followup"
    return "new"


class ConversationTracker:
    """Thread-safe bounded conversational state kept separate from MemoryStore."""

    def __init__(
        self,
        *,
        max_recent_turns: int = 12,
        max_summary_chars: int = 900,
    ) -> None:
        self.max_recent_turns = max(4, int(max_recent_turns))
        self.max_summary_chars = max(200, int(max_summary_chars))
        self._lock = threading.Lock()
        self._recent: list[TurnRecord] = []
        self._summary_lines: list[str] = []
        self._recent_files: list[str] = []
        self._recent_urls: list[str] = []
        self._last_result_summary: str = ""
        self._active_tasks: dict[str, dict[str, str]] = {}
        self._last_window_title: str = ""
        self._last_observation_summary: str = ""

    def _remember_unique(self, bucket: list[str], items: tuple[str, ...], limit: int = 6) -> None:
        for item in items:
            if item in bucket:
                bucket.remove(item)
            bucket.insert(0, item)
        del bucket[limit:]

    def record_turn(self, role: str, text: str, *, source: str = "text") -> TurnRecord:
        clean = (text or "").strip()
        with self._lock:
            intent = classify_turn(clean, has_prior_turns=bool(self._recent)) if role == "user" else "reply"
            ents = extract_entities(clean)
            rec = TurnRecord(role=role, text=clean, source=source, intent=intent, entities=ents)
            self._recent.append(rec)
            self._remember_unique(self._recent_files, ents["files"])
            self._remember_unique(self._recent_urls, ents["urls"])
            if role == "assistant" and clean:
                self._last_result_summary = clean[:280]
            # Roll oldest turns into compact summary rather than sending unbounded history.
            while len(self._recent) > self.max_recent_turns:
                old = self._recent.pop(0)
                snippet = " ".join(old.text.split())[:110]
                self._summary_lines.append(f"{old.role}: {snippet}")
                while len("\n".join(self._summary_lines)) > self.max_summary_chars and self._summary_lines:
                    self._summary_lines.pop(0)
            return rec

    def update_task_state(self, task_id: str, *, goal: str = "", status: str = "") -> None:
        if not task_id:
            return
        with self._lock:
            cur = self._active_tasks.get(task_id, {"goal": "", "status": ""})
            if goal:
                cur["goal"] = goal[:120]
            if status:
                cur["status"] = status
            self._active_tasks[task_id] = cur
            if len(self._active_tasks) > 10:
                oldest = next(iter(self._active_tasks))
                self._active_tasks.pop(oldest, None)

    def record_observation(self, *, window_title: str = "", summary: str = "") -> None:
        with self._lock:
            if window_title:
                self._last_window_title = window_title[:160]
            if summary:
                self._last_observation_summary = summary[:320]

    def resolve_reference(self, text: str) -> ReferenceResolution:
        """Resolve conversational references conservatively without inventing context."""
        low = (text or "").lower()
        with self._lock:
            if any(p in low for p in ("that file", "this file", "the file", "same file")):
                if not self._recent_files:
                    return ReferenceResolution("file", None, True, (), "No file mentioned recently; please specify which file.")
                if len(self._recent_files) == 1:
                    return ReferenceResolution("file", self._recent_files[0], False, tuple(self._recent_files))
                # Recent distinct file check: ambiguous if prompt doesn't disambiguate.
                return ReferenceResolution("file", None, True, tuple(self._recent_files[:3]), "Multiple recent files found; please clarify which one.")

            if any(p in low for p in ("that url", "that link", "that site", "that page")):
                if not self._recent_urls:
                    return ReferenceResolution("url", None, True, (), "No URL mentioned recently.")
                if len(self._recent_urls) == 1:
                    return ReferenceResolution("url", self._recent_urls[0], False, tuple(self._recent_urls))
                return ReferenceResolution("url", None, True, tuple(self._recent_urls[:3]), "Multiple recent URLs found; please clarify which one.")

            if any(p in low for p in ("continue", "resume", "previous task", "that task")):
                active = [tid for tid, info in self._active_tasks.items() if info["status"] in ("queued", "running", "waiting_for_approval", "interrupted")]
                if len(active) == 1:
                    return ReferenceResolution("task", active[0], False, tuple(active))
                if len(active) > 1:
                    return ReferenceResolution("task", None, True, tuple(active), "Multiple active tasks exist; please specify which task ID.")
                if self._active_tasks:
                    last_id = list(self._active_tasks.keys())[-1]
                    return ReferenceResolution("task", last_id, False, (last_id,))
                return ReferenceResolution("task", None, True, (), "No prior task recorded in this session.")

            if any(p in low for p in ("previous result", "last result", "do the same")):
                if self._last_result_summary:
                    return ReferenceResolution("result", self._last_result_summary, False, (self._last_result_summary,))
                return ReferenceResolution("result", None, True, (), "No previous assistant result yet.")

        return ReferenceResolution("none", None, False, ())

    def format_context_block(self, user_text: str = "") -> str:
        """Compact, bounded context summary safe to inject into AgentLoop/voice prompts."""
        with self._lock:
            lines: list[str] = []
            if self._summary_lines:
                lines.append("Earlier session summary:")
                lines.extend(f"- {ln}" for ln in self._summary_lines[-6:])
            if self._active_tasks:
                t_parts = [f"{tid}({info['status']}: {info['goal'][:40]})" for tid, info in list(self._active_tasks.items())[-4:]]
                lines.append("Session tasks: " + "; ".join(t_parts))
            if self._recent_files:
                lines.append("Recently referenced files: " + ", ".join(self._recent_files[:3]))
            if self._last_window_title:
                lines.append("Last observed window: " + self._last_window_title)
            if self._last_observation_summary:
                lines.append("Last screen/visual note: " + self._last_observation_summary[:200])
        if user_text:
            ref = self.resolve_reference(user_text)
            if ref.kind != "none":
                if ref.ambiguous:
                    lines.append(f"Reference ambiguity ({ref.kind}): {ref.note} Candidates: {', '.join(ref.candidates) or 'none'}. Ask the user to clarify.")
                elif ref.resolved:
                    lines.append(f"Resolved reference ({ref.kind}): {ref.resolved}")
        return "\n".join(lines)[:1400]

    def clear(self) -> None:
        with self._lock:
            self._recent.clear()
            self._summary_lines.clear()
            self._recent_files.clear()
            self._recent_urls.clear()
            self._last_result_summary = ""
            self._active_tasks.clear()
            self._last_window_title = ""
            self._last_observation_summary = ""

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "recent_turn_count": len(self._recent),
                "summary_lines": len(self._summary_lines),
                "recent_files": list(self._recent_files),
                "recent_urls": list(self._recent_urls),
                "active_tasks": dict(self._active_tasks),
                "last_window_title": self._last_window_title,
            }
