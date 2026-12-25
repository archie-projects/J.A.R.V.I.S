"""SQLite persistence for asynchronous agent task state (separate from memory/audit)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from src.audit import redact_audit_text

from .models import (
    AgentTask,
    PlanStep,
    StepEvidence,
    TaskStatus,
    VerificationState,
    utc_now_iso,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0.0,
    current_step TEXT NOT NULL DEFAULT '',
    plan_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    verification_state TEXT NOT NULL DEFAULT 'attempted',
    result_summary TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    steps_used INTEGER NOT NULL DEFAULT 0,
    replan_count INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    parent_task_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    executed_keys_json TEXT NOT NULL DEFAULT '[]',
    recovery_json TEXT NOT NULL DEFAULT '[]',
    budget_json TEXT NOT NULL DEFAULT '{}',
    checkpoint_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_updated_at ON tasks(updated_at DESC);
"""


class TaskStore:
    """Thread-safe SQLite store persisting sanitized AgentTask snapshots."""

    def __init__(self, db_path: str | Path, *, secrets: tuple[str, ...] = ()) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._secrets = secrets
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            cols = {str(r["name"]) for r in self._conn.execute("PRAGMA table_info(tasks)").fetchall()}
            migrations = [
                ("executed_keys_json", "ALTER TABLE tasks ADD COLUMN executed_keys_json TEXT NOT NULL DEFAULT '[]'"),
                ("recovery_json", "ALTER TABLE tasks ADD COLUMN recovery_json TEXT NOT NULL DEFAULT '[]'"),
                ("budget_json", "ALTER TABLE tasks ADD COLUMN budget_json TEXT NOT NULL DEFAULT '{}'"),
                ("checkpoint_note", "ALTER TABLE tasks ADD COLUMN checkpoint_note TEXT NOT NULL DEFAULT ''"),
            ]
            for col, ddl in migrations:
                if col not in cols:
                    self._conn.execute(ddl)
            self._conn.commit()

    def _redact(self, text: str | None) -> str | None:
        if text is None:
            return None
        return redact_audit_text(text, extra_secrets=self._secrets)

    def save(self, task: AgentTask) -> None:
        clean_goal = self._redact(task.goal) or ""
        clean_step = self._redact(task.current_step) or ""
        clean_summary = self._redact(task.result_summary) or ""
        clean_err = self._redact(task.error)
        plan_json = json.dumps([p.to_dict() for p in task.plan], ensure_ascii=False)
        ev_json = json.dumps([e.to_dict() for e in task.evidence], ensure_ascii=False)
        meta_json = json.dumps(task.metadata or {}, ensure_ascii=False)
        keys_json = json.dumps(list(task.executed_mutation_keys), ensure_ascii=False)
        rec_json = json.dumps(list(task.recovery_events), ensure_ascii=False)
        bud_json = json.dumps(task.budget or {}, ensure_ascii=False)
        clean_note = (self._redact(task.checkpoint_note) or "")[:400]
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tasks (
                    task_id, goal, status, progress, current_step,
                    plan_json, evidence_json, verification_state,
                    result_summary, error, created_at, updated_at,
                    started_at, finished_at, steps_used, replan_count,
                    provider, model, parent_task_id, metadata_json,
                    executed_keys_json, recovery_json, budget_json, checkpoint_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status=excluded.status,
                    progress=excluded.progress,
                    current_step=excluded.current_step,
                    plan_json=excluded.plan_json,
                    evidence_json=excluded.evidence_json,
                    verification_state=excluded.verification_state,
                    result_summary=excluded.result_summary,
                    error=excluded.error,
                    updated_at=excluded.updated_at,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    steps_used=excluded.steps_used,
                    replan_count=excluded.replan_count,
                    provider=excluded.provider,
                    model=excluded.model,
                    metadata_json=excluded.metadata_json,
                    executed_keys_json=excluded.executed_keys_json,
                    recovery_json=excluded.recovery_json,
                    budget_json=excluded.budget_json,
                    checkpoint_note=excluded.checkpoint_note
                """,
                (
                    task.task_id,
                    clean_goal,
                    task.status.value,
                    float(task.progress),
                    clean_step,
                    plan_json,
                    ev_json,
                    task.verification_state.value,
                    clean_summary,
                    clean_err,
                    task.created_at,
                    task.updated_at,
                    task.started_at,
                    task.finished_at,
                    int(task.steps_used),
                    int(task.replan_count),
                    task.provider,
                    task.model,
                    task.parent_task_id,
                    meta_json,
                    keys_json,
                    rec_json,
                    bud_json,
                    clean_note,
                ),
            )
            self._conn.commit()

    def _row_to_task(self, row: sqlite3.Row) -> AgentTask:
        try:
            status = TaskStatus(row["status"])
        except ValueError:
            status = TaskStatus.FAILED
        try:
            vstate = VerificationState(row["verification_state"])
        except ValueError:
            vstate = VerificationState.ATTEMPTED
        try:
            plan_raw = json.loads(row["plan_json"] or "[]")
            plan = tuple(PlanStep.from_dict(x) for x in plan_raw if isinstance(x, dict))
        except json.JSONDecodeError:
            plan = ()
        try:
            ev_raw = json.loads(row["evidence_json"] or "[]")
            evidence = tuple(StepEvidence.from_dict(x) for x in ev_raw if isinstance(x, dict))
        except json.JSONDecodeError:
            evidence = ()
        try:
            meta_raw = json.loads(row["metadata_json"] or "{}")
            metadata: dict[str, Any] = meta_raw if isinstance(meta_raw, dict) else {}
        except json.JSONDecodeError:
            metadata = {}
        keys_present = set(row.keys())
        try:
            ex_keys = tuple(str(x) for x in json.loads(row["executed_keys_json"] or "[]")) if "executed_keys_json" in keys_present else ()
        except json.JSONDecodeError:
            ex_keys = ()
        try:
            rec_evs = tuple(str(x) for x in json.loads(row["recovery_json"] or "[]")) if "recovery_json" in keys_present else ()
        except json.JSONDecodeError:
            rec_evs = ()
        try:
            bud = json.loads(row["budget_json"] or "{}") if "budget_json" in keys_present else {}
            if not isinstance(bud, dict):
                bud = {}
        except json.JSONDecodeError:
            bud = {}
        cp_note = str(row["checkpoint_note"] or "") if "checkpoint_note" in keys_present else ""

        return AgentTask(
            task_id=row["task_id"],
            goal=row["goal"],
            status=status,
            progress=float(row["progress"]),
            current_step=row["current_step"],
            plan=plan,
            evidence=evidence,
            verification_state=vstate,
            result_summary=row["result_summary"],
            error=row["error"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            steps_used=int(row["steps_used"]),
            replan_count=int(row["replan_count"]),
            provider=row["provider"],
            model=row["model"],
            parent_task_id=row["parent_task_id"],
            metadata=metadata,
            executed_mutation_keys=ex_keys,
            recovery_events=rec_evs,
            budget=bud,
            checkpoint_note=cp_note,
        )

    def get(self, task_id: str) -> AgentTask | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        return self._row_to_task(row) if row else None

    def list_tasks(
        self,
        *,
        status: TaskStatus | str | None = None,
        limit: int = 20,
    ) -> list[AgentTask]:
        lim = max(1, min(100, int(limit)))
        with self._lock:
            if status is not None:
                sval = status.value if isinstance(status, TaskStatus) else str(status)
                rows = self._conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                    (sval, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM tasks ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def mark_interrupted_tasks(self) -> int:
        """Distinguish safe RESUMABLE tasks from INTERRUPTED tasks with uncertain mutations."""
        now = utc_now_iso()
        count = 0
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT task_id, executed_keys_json, recovery_json
                FROM tasks
                WHERE status IN ('queued', 'running', 'waiting_for_approval')
                """
            ).fetchall()
            for r in rows:
                try:
                    muts = json.loads(r["executed_keys_json"] or "[]")
                except json.JSONDecodeError:
                    muts = []
                try:
                    recs = json.loads(r["recovery_json"] or "[]")
                except json.JSONDecodeError:
                    recs = []
                if muts:
                    new_status = TaskStatus.INTERRUPTED.value
                    note = "Restarted with prior mutation(s); verify state before resuming (will not blindly replay)."
                else:
                    new_status = TaskStatus.RESUMABLE.value
                    note = "Restarted before any mutating action; safe to resume."
                recs.append(f"restart_recovery:{new_status}")
                self._conn.execute(
                    """
                    UPDATE tasks
                    SET status = ?, checkpoint_note = ?, recovery_json = ?, updated_at = ?
                    WHERE task_id = ?
                    """,
                    (new_status, note, json.dumps(recs[-20:], ensure_ascii=False), now, r["task_id"]),
                )
                count += 1
            self._conn.commit()
        return count

    def close(self) -> None:
        with self._lock:
            self._conn.close()
