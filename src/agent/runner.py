"""Non-blocking AsyncTaskRunner managing concurrent background agent tasks."""

from __future__ import annotations

import contextvars
import logging
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from typing import Any, Callable

from src.audit import AuditStatus, AuditStore
from src.memory import MemoryCategory, MemorySecurityError, MemoryStore

from .loop import AgentLoop
from .models import (
    TERMINAL_TASK_STATUSES,
    AgentTask,
    TaskStatus,
    VerificationState,
    utc_now_iso,
)
from .store import TaskStore

logger = logging.getLogger(__name__)

_ACTIVE_TASK_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "jarvis_active_task_id",
    default=None,
)

TaskUpdateCallback = Callable[[AgentTask], None]


class AsyncTaskRunner:
    """Runs independent AgentLoop tasks in the background without blocking voice/HUD."""

    def __init__(
        self,
        loop: AgentLoop,
        *,
        task_store: TaskStore | None = None,
        audit_store: AuditStore | None = None,
        memory_store: MemoryStore | None = None,
        memory_project: str = "J.A.R.V.I.S.",
        save_task_summaries: bool = True,
        max_concurrent: int = 3,
        default_timeout_seconds: float = 180.0,
        on_task_update: TaskUpdateCallback | None = None,
    ) -> None:
        self.loop = loop
        self.task_store = task_store
        self.audit_store = audit_store
        self.memory_store = memory_store
        self.memory_project = memory_project
        self.save_task_summaries = save_task_summaries
        self.max_concurrent = max(1, int(max_concurrent))
        self.default_timeout_seconds = max(5.0, float(default_timeout_seconds))
        self._on_task_update = on_task_update

        self._lock = threading.Lock()
        self._tasks: dict[str, AgentTask] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._pause_events: dict[str, threading.Event] = {}
        self._futures: dict[str, Future[AgentTask]] = {}
        self._order: list[str] = []
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_concurrent,
            thread_name_prefix="jarvis-task",
        )

        if self.task_store is not None:
            try:
                self.task_store.mark_interrupted_tasks()
                for t in self.task_store.list_tasks(limit=25):
                    self._tasks[t.task_id] = t
                    self._order.append(t.task_id)
            except Exception as exc:
                logger.warning("TaskStore initialization warning: %s", exc)

    def set_update_callback(self, cb: TaskUpdateCallback | None) -> None:
        self._on_task_update = cb

    def _audit(self, task: AgentTask, status: AuditStatus, summary: str) -> None:
        if self.audit_store is None:
            return
        self.audit_store.record_safely(
            tool_name="agent_task",
            action_name=f"task_{status.value}",
            category="agent_task",
            target=task.task_id,
            approval_status="not_required",
            status=status,
            summary=summary,
            failure_reason=task.error,
            metadata={
                "task_id": task.task_id,
                "goal": task.goal[:200],
                "verification_state": task.verification_state.value,
                "steps_used": task.steps_used,
                "replan_count": task.replan_count,
            },
        )

    def _publish(self, task: AgentTask) -> None:
        with self._lock:
            self._tasks[task.task_id] = task
            if task.task_id not in self._order:
                self._order.insert(0, task.task_id)
            else:
                self._order.remove(task.task_id)
                self._order.insert(0, task.task_id)
        if self.task_store is not None:
            try:
                self.task_store.save(task)
            except Exception as exc:
                logger.warning("TaskStore save warning: %s", exc)
        if self._on_task_update is not None:
            try:
                self._on_task_update(task)
            except Exception as exc:
                logger.debug("Task update callback error: %s", exc)

    def notify_approval_waiting(self, waiting: bool, *, detail: str = "") -> None:
        """Called by an ApprovalHandler when running inside a background task thread."""
        task_id = _ACTIVE_TASK_ID.get()
        if not task_id:
            return
        with self._lock:
            cur = self._tasks.get(task_id)
        if cur is None or cur.is_terminal:
            return
        updated = replace(
            cur,
            status=TaskStatus.WAITING_APPROVAL if waiting else TaskStatus.RUNNING,
            current_step=detail or ("Waiting for user approval" if waiting else "Resuming after approval"),
            updated_at=utc_now_iso(),
        )
        self._publish(updated)

    def submit(
        self,
        goal: str,
        *,
        timeout_seconds: float | None = None,
        parent_task_id: str | None = None,
        prior_context: str = "",
        skip_mutation_keys: frozenset[str] = frozenset(),
        metadata: dict[str, Any] | None = None,
    ) -> AgentTask:
        """Queue a goal for immediate non-blocking background execution."""
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise ValueError("Task goal must not be empty.")

        task_id = uuid.uuid4().hex[:10]
        now = utc_now_iso()
        task = AgentTask(
            task_id=task_id,
            goal=clean_goal,
            status=TaskStatus.QUEUED,
            progress=0.0,
            current_step="Queued",
            created_at=now,
            updated_at=now,
            parent_task_id=parent_task_id,
            executed_mutation_keys=tuple(sorted(skip_mutation_keys)),
            metadata=dict(metadata or {}),
        )
        cancel_ev = threading.Event()
        pause_ev = threading.Event()
        eff_timeout = (
            float(timeout_seconds)
            if timeout_seconds is not None and timeout_seconds > 0
            else self.default_timeout_seconds
        )

        with self._lock:
            self._cancel_events[task_id] = cancel_ev
            self._pause_events[task_id] = pause_ev
        self._publish(task)
        self._audit(task, AuditStatus.ALLOWED, f"Submitted task {task_id}: {clean_goal[:120]}")

        fut = self._executor.submit(
            self._run_worker,
            task,
            cancel_ev,
            pause_ev,
            eff_timeout,
            prior_context,
            skip_mutation_keys,
        )
        with self._lock:
            self._futures[task_id] = fut
        return task

    def _run_worker(
        self,
        task: AgentTask,
        cancel_ev: threading.Event,
        pause_ev: threading.Event,
        timeout_seconds: float,
        prior_context: str,
        skip_mutation_keys: frozenset[str] = frozenset(),
    ) -> AgentTask:
        token = _ACTIVE_TASK_ID.set(task.task_id)
        try:
            final = self.loop.run(
                task,
                cancel_event=cancel_ev,
                pause_event=pause_ev,
                timeout_seconds=timeout_seconds,
                prior_context=prior_context,
                skip_mutation_keys=skip_mutation_keys,
                on_progress=self._publish,
            )
        except Exception as exc:
            now = utc_now_iso()
            final = replace(
                task,
                status=TaskStatus.FAILED,
                verification_state=VerificationState.FAILED,
                error=str(exc),
                result_summary=f"Unexpected task error: {exc}",
                updated_at=now,
                finished_at=now,
            )
            self._publish(final)
        finally:
            _ACTIVE_TASK_ID.reset(token)
            with self._lock:
                self._cancel_events.pop(task.task_id, None)
                self._pause_events.pop(task.task_id, None)

        audit_map = {
            TaskStatus.COMPLETED: AuditStatus.SUCCEEDED,
            TaskStatus.FAILED: AuditStatus.FAILED,
            TaskStatus.CANCELLED: AuditStatus.DECLINED,
            TaskStatus.TIMED_OUT: AuditStatus.TIMEOUT,
        }
        self._audit(
            final,
            audit_map.get(final.status, AuditStatus.FAILED),
            f"Task {final.task_id} -> {final.status.value} ({final.verification_state.value})",
        )

        # Persist only concise verified summaries (never raw intermediate tokens).
        if (
            self.save_task_summaries
            and self.memory_store is not None
            and final.status == TaskStatus.COMPLETED
            and final.verification_state == VerificationState.VERIFIED
            and final.result_summary
        ):
            try:
                note = f"Task {final.task_id} ({final.goal[:80]}): {final.result_summary[:240]}"
                self.memory_store.add(
                    note,
                    category=MemoryCategory.CONTEXT,
                    tags=("task_summary", final.task_id),
                    project=self.memory_project,
                    importance=2,
                    confidence=0.9,
                    source="agent_task_verified",
                )
            except (MemorySecurityError, Exception) as exc:
                logger.debug("Skipped saving task summary to memory: %s", exc)

        return final

    def get_task(self, task_id: str) -> AgentTask | None:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is not None:
            return task
        if self.task_store is not None:
            return self.task_store.get(task_id)
        return None

    def latest_task(self, *, active_only: bool = False) -> AgentTask | None:
        with self._lock:
            for tid in self._order:
                t = self._tasks.get(tid)
                if t is None:
                    continue
                if active_only and t.is_terminal:
                    continue
                return t
        return None

    def active_tasks(self) -> list[AgentTask]:
        with self._lock:
            return [
                self._tasks[tid]
                for tid in self._order
                if tid in self._tasks and self._tasks[tid].status not in TERMINAL_TASK_STATUSES
            ]

    def list_tasks(self, *, include_finished: bool = True, limit: int = 20) -> list[AgentTask]:
        with self._lock:
            items = [
                self._tasks[tid]
                for tid in self._order
                if tid in self._tasks and (include_finished or not self._tasks[tid].is_terminal)
            ]
        return items[: max(1, min(100, int(limit)))]

    def cancel_task(self, task_id: str | None = None) -> AgentTask | None:
        """Request cancellation of `task_id` (or the latest active task if None)."""
        target = self.get_task(task_id) if task_id else self.latest_task(active_only=True)
        if target is None:
            return None
        with self._lock:
            ev = self._cancel_events.get(target.task_id)
        if ev is not None:
            ev.set()
        if not target.is_terminal:
            cancelled = replace(
                target,
                status=TaskStatus.CANCELLED,
                current_step="Cancellation requested",
                updated_at=utc_now_iso(),
                finished_at=utc_now_iso(),
            )
            self._publish(cancelled)
            return cancelled
        return target

    def cancel_all(self) -> int:
        active = self.active_tasks()
        for t in active:
            self.cancel_task(t.task_id)
        return len(active)

    def pause_task(self, task_id: str | None = None) -> AgentTask | None:
        """Pause a running task cleanly at the next step boundary."""
        target = self.get_task(task_id) if task_id else self.latest_task(active_only=True)
        if target is None or target.is_terminal:
            return None
        with self._lock:
            ev = self._pause_events.get(target.task_id)
        if ev is not None:
            ev.set()
        paused = replace(
            target,
            status=TaskStatus.PAUSED,
            current_step="Pause requested (checkpointing at step boundary)",
            updated_at=utc_now_iso(),
        )
        self._publish(paused)
        return paused

    def retry_task(self, task_id: str | None = None) -> AgentTask | None:
        """Retry a failed/timed-out/blocked task while preserving mutation idempotency."""
        prev = self.get_task(task_id) if task_id else self.latest_task(active_only=False)
        if prev is None:
            return None
        return self.resume_task(
            prev.task_id,
            instruction=f"Retry task carefully (skip already-executed mutations): {prev.goal}",
        )

    def resume_task(self, task_id: str | None = None, instruction: str = "") -> AgentTask | None:
        """Submit a continuation task carrying checkpoint evidence & mutation idempotency keys."""
        prev = self.get_task(task_id) if task_id else self.latest_task(active_only=False)
        if prev is None:
            return None
        ev_lines = [
            f"- Step {e.step_number} {e.tool_name} [{e.outcome.value}]: {e.summary}"
            for e in prev.evidence[-8:]
        ]
        mut_note = ""
        if prev.executed_mutation_keys:
            mut_note = (
                f"\nAlready-executed mutation keys (DO NOT blindly replay; verify state first): "
                f"{', '.join(prev.executed_mutation_keys)}"
            )
        prior = (
            f"Previous task id={prev.task_id} status={prev.status.value} "
            f"verification={prev.verification_state.value}\n"
            f"Previous goal: {prev.goal}\n"
            f"Previous summary: {prev.result_summary}\n"
            f"Checkpoint note: {prev.checkpoint_note}{mut_note}\n"
            "Evidence:\n" + ("\n".join(ev_lines) if ev_lines else "- none")
        )
        new_goal = instruction.strip() or f"Continue previous task: {prev.goal}"
        return self.submit(
            new_goal,
            parent_task_id=prev.task_id,
            prior_context=prior,
            skip_mutation_keys=frozenset(prev.executed_mutation_keys),
        )

    def wait_for_task(self, task_id: str, *, timeout: float = 30.0) -> AgentTask | None:
        with self._lock:
            fut = self._futures.get(task_id)
        if fut is not None:
            try:
                return fut.result(timeout=timeout)
            except Exception:
                return self.get_task(task_id)
        return self.get_task(task_id)

    def spoken_status_summary(self, task_id: str | None = None) -> str:
        """Return a concise plain-English summary suitable for spoken TTS output."""
        if task_id:
            t = self.get_task(task_id)
            if t is None:
                return f"I could not find a task with id {task_id}."
            pct = int(round(t.progress * 100))
            if t.is_terminal:
                return (
                    f"Task {t.task_id} {t.status.value} ({t.verification_state.value}). "
                    f"{t.result_summary[:180]}"
                )
            return f"Task {t.task_id} is {t.status.value}, {pct} percent done: {t.current_step}."

        active = self.active_tasks()
        if not active:
            latest = self.latest_task()
            if latest is None:
                return "I am not running any background tasks right now."
            return (
                f"No tasks are running. The latest task ({latest.task_id}) "
                f"{latest.status.value}: {latest.result_summary[:140]}"
            )
        if len(active) == 1:
            t = active[0]
            pct = int(round(t.progress * 100))
            return f"I am working on task {t.task_id}: {t.goal[:80]}. It is {t.status.value}, {pct} percent done."
        return f"I have {len(active)} active background tasks: " + ", ".join(
            f"{t.task_id} ({t.status.value})" for t in active[:3]
        )

    def shutdown(self, *, wait: bool = False) -> None:
        self.cancel_all()
        self._executor.shutdown(wait=wait, cancel_futures=True)
