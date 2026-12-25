"""Registers general-purpose background task tools into ToolRegistry."""

from __future__ import annotations

from typing import Any

from src.brain.models import ToolSpec
from src.runtime.tools import ToolExecutionResult, ToolRegistry

from .runner import AsyncTaskRunner


def register_task_tools(registry: ToolRegistry, runner: AsyncTaskRunner) -> None:
    """Expose async task control tools to both voice and text interfaces."""

    def _start(args: dict[str, Any]) -> ToolExecutionResult:
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return ToolExecutionResult(ok=False, tool="task_start", error="Field 'goal' is required.")
        timeout = args.get("timeout_seconds")
        try:
            task = runner.submit(goal, timeout_seconds=float(timeout) if timeout else None)
        except ValueError as exc:
            return ToolExecutionResult(ok=False, tool="task_start", error=str(exc))
        return ToolExecutionResult(
            ok=True,
            tool="task_start",
            data={
                "task_id": task.task_id,
                "status": task.status.value,
                "goal": task.goal,
                "note": "Running in the background; voice remains responsive.",
            },
        )

    def _list(args: dict[str, Any]) -> ToolExecutionResult:
        include_finished = bool(args.get("include_finished", False))
        limit = int(args.get("limit", 10))
        tasks = runner.list_tasks(include_finished=include_finished, limit=limit)
        return ToolExecutionResult(
            ok=True,
            tool="task_list",
            data={
                "active_count": len(runner.active_tasks()),
                "tasks": [t.brief() for t in tasks],
                "summary": runner.spoken_status_summary(),
            },
        )

    def _status(args: dict[str, Any]) -> ToolExecutionResult:
        tid = args.get("task_id")
        task = runner.get_task(str(tid)) if tid else runner.latest_task()
        if task is None:
            return ToolExecutionResult(
                ok=False,
                tool="task_status",
                error=f"Task '{tid}' not found." if tid else "No tasks have been run yet.",
            )
        return ToolExecutionResult(
            ok=True,
            tool="task_status",
            data={**task.to_dict(), "spoken_summary": runner.spoken_status_summary(task.task_id)},
        )

    def _cancel(args: dict[str, Any]) -> ToolExecutionResult:
        tid = args.get("task_id")
        task = runner.cancel_task(str(tid) if tid else None)
        if task is None:
            return ToolExecutionResult(
                ok=False,
                tool="task_cancel",
                error="No matching active task to cancel.",
            )
        return ToolExecutionResult(ok=True, tool="task_cancel", data=task.brief())

    def _continue(args: dict[str, Any]) -> ToolExecutionResult:
        tid = args.get("task_id")
        instruction = str(args.get("instruction") or "")
        task = runner.resume_task(str(tid) if tid else None, instruction=instruction)
        if task is None:
            return ToolExecutionResult(
                ok=False,
                tool="task_continue",
                error="No previous task found to continue.",
            )
        return ToolExecutionResult(ok=True, tool="task_continue", data=task.brief())

    def _pause(args: dict[str, Any]) -> ToolExecutionResult:
        tid = args.get("task_id")
        task = runner.pause_task(str(tid) if tid else None)
        if task is None:
            return ToolExecutionResult(ok=False, tool="task_pause", error="No active task to pause.")
        return ToolExecutionResult(ok=True, tool="task_pause", data=task.brief())

    def _retry(args: dict[str, Any]) -> ToolExecutionResult:
        tid = args.get("task_id")
        task = runner.retry_task(str(tid) if tid else None)
        if task is None:
            return ToolExecutionResult(ok=False, tool="task_retry", error="No task found to retry.")
        return ToolExecutionResult(ok=True, tool="task_retry", data=task.brief())

    registry.register(
        ToolSpec(
            name="task_start",
            description=(
                "Start a multi-step or long-running goal as a background task so voice "
                "stays responsive. Returns a task_id immediately."
            ),
            parameters={
                "type": "object",
                "required": ["goal"],
                "properties": {
                    "goal": {"type": "string", "description": "Natural-language goal to accomplish."},
                    "timeout_seconds": {"type": "number"},
                },
            },
            category="action",
        ),
        _start,
        is_action=True,
    )
    registry.register(
        ToolSpec(
            name="task_list",
            description="List running (and optionally finished) background tasks and progress.",
            parameters={
                "type": "object",
                "properties": {
                    "include_finished": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
            },
            category="observe",
        ),
        _list,
        is_action=False,
    )
    registry.register(
        ToolSpec(
            name="task_status",
            description="Inspect status, plan, progress, verification evidence, and summary of a task.",
            parameters={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string", "description": "Optional task id; defaults to latest task."},
                },
            },
            category="observe",
        ),
        _status,
        is_action=False,
    )
    registry.register(
        ToolSpec(
            name="task_cancel",
            description="Cancel a running or queued background task (defaults to latest active task).",
            parameters={
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
            },
            category="action",
        ),
        _cancel,
        is_action=True,
    )
    registry.register(
        ToolSpec(
            name="task_continue",
            description="Continue a previous task using its recorded plan and verified evidence.",
            parameters={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "instruction": {"type": "string"},
                },
            },
            category="action",
        ),
        _continue,
        is_action=True,
    )
    registry.register(
        ToolSpec(
            name="task_pause",
            description="Pause a running background task cleanly at the next step boundary.",
            parameters={"type": "object", "properties": {"task_id": {"type": "string"}}},
            category="action",
        ),
        _pause,
        is_action=True,
    )
    registry.register(
        ToolSpec(
            name="task_retry",
            description="Retry a failed/blocked/interrupted task safely without blindly replaying executed mutations.",
            parameters={"type": "object", "properties": {"task_id": {"type": "string"}}},
            category="action",
        ),
        _retry,
        is_action=True,
    )
