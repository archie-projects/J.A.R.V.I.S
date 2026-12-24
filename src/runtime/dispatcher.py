"""Validated, timeout-guarded, audit-logged tool execution dispatcher."""

from __future__ import annotations

import concurrent.futures
import contextvars
import logging
import time
from typing import Any

from src.audit import AuditStatus, AuditStore, redact_audit_text
from src.brain.models import ToolCall

from .tools import ToolExecutionResult, ToolRegistry

logger = logging.getLogger(__name__)


def _extract_target(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    for key in ("address", "window", "name", "workspace", "command", "query", "project"):
        val = args.get(key)
        if val is not None and val != "":
            if isinstance(val, (list, tuple)):
                return " ".join(str(x) for x in val[:4])
            return str(val)
    return ""


class ToolDispatcher:
    """Validates tool calls against ToolRegistry, enforces timeouts, and logs audits."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        timeout_seconds: float = 25.0,
        secrets: tuple[str, ...] = (),
        audit_store: AuditStore | None = None,
    ) -> None:
        self.registry = registry
        self.timeout_seconds = max(0.5, float(timeout_seconds))
        self._secrets = secrets
        self.audit_store = audit_store

    def _record_audit(
        self,
        *,
        tool_name: str,
        category: str,
        target: str,
        approval_status: str,
        status: AuditStatus,
        duration_ms: float = 0.0,
        summary: str = "",
        failure_reason: str | None = None,
        args: Any = None,
    ) -> None:
        if self.audit_store is None:
            return
        self.audit_store.record_safely(
            tool_name=tool_name,
            action_name=tool_name,
            category=category,
            target=target,
            approval_status=approval_status,
            status=status,
            duration_ms=duration_ms,
            summary=summary,
            failure_reason=failure_reason,
            metadata={"args": args} if isinstance(args, dict) else {},
        )

    def dispatch(self, call: ToolCall) -> ToolExecutionResult:
        target = _extract_target(call.arguments)
        entry = self.registry.get(call.name)
        if entry is None:
            err = f"Unknown or unregistered tool '{call.name}'."
            logger.warning("Rejected unknown tool request: %s", call.name)
            self._record_audit(
                tool_name=call.name,
                category="unregistered",
                target=target,
                approval_status="blocked",
                status=AuditStatus.BLOCKED,
                summary="Rejected unknown tool request",
                failure_reason=err,
            )
            return ToolExecutionResult(ok=False, tool=call.name, error=err, refused=True)

        category = entry.spec.category or ("action" if entry.is_action else "observe")
        required = entry.spec.parameters.get("required") or []
        if not isinstance(call.arguments, dict):
            err = "Tool arguments must be a JSON object."
            self._record_audit(
                tool_name=call.name,
                category=category,
                target=target,
                approval_status="not_required",
                status=AuditStatus.FAILED,
                failure_reason=err,
            )
            return ToolExecutionResult(ok=False, tool=call.name, error=err)

        missing = [field for field in required if field not in call.arguments]
        if missing:
            err = f"Missing required argument(s): {', '.join(missing)}."
            self._record_audit(
                tool_name=call.name,
                category=category,
                target=target,
                approval_status="not_required",
                status=AuditStatus.FAILED,
                failure_reason=err,
                args=call.arguments,
            )
            return ToolExecutionResult(ok=False, tool=call.name, error=err)

        logger.debug(
            "Dispatching tool '%s' (is_action=%s) args=%s",
            call.name,
            entry.is_action,
            redact_audit_text(str(call.arguments), extra_secrets=self._secrets),
        )

        start = time.monotonic()
        ctx = contextvars.copy_context()
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(ctx.run, entry.handler, dict(call.arguments))
        try:
            result = future.result(timeout=self.timeout_seconds)
            elapsed_ms = (time.monotonic() - start) * 1000.0
            clean_err = (
                redact_audit_text(result.error, extra_secrets=self._secrets)
                if result.error
                else None
            )

            if result.ok:
                audit_status = AuditStatus.SUCCEEDED
                approval_status = "not_required"
            elif result.declined:
                audit_status = AuditStatus.DECLINED
                approval_status = "declined"
            elif result.refused:
                audit_status = AuditStatus.DENIED
                approval_status = "denied"
            else:
                audit_status = AuditStatus.FAILED
                approval_status = "not_required"

            self._record_audit(
                tool_name=call.name,
                category=category,
                target=target,
                approval_status=approval_status,
                status=audit_status,
                duration_ms=elapsed_ms,
                summary=f"{call.name} -> {audit_status.value}",
                failure_reason=clean_err,
                args=call.arguments,
            )
            return ToolExecutionResult(
                ok=result.ok,
                tool=result.tool,
                data=result.data,
                error=clean_err,
                refused=result.refused,
                approval_required=result.approval_required,
                declined=result.declined,
                duration_ms=elapsed_ms,
            )
        except concurrent.futures.TimeoutError:
            future.cancel()
            elapsed_ms = (time.monotonic() - start) * 1000.0
            err = f"Tool '{call.name}' timed out after {self.timeout_seconds}s."
            self._record_audit(
                tool_name=call.name,
                category=category,
                target=target,
                approval_status="not_required",
                status=AuditStatus.TIMEOUT,
                duration_ms=elapsed_ms,
                failure_reason=err,
                args=call.arguments,
            )
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error=err,
                duration_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = (time.monotonic() - start) * 1000.0
            safe_err = redact_audit_text(f"Tool execution error: {exc}", extra_secrets=self._secrets)
            logger.error("Tool '%s' raised an exception: %s", call.name, safe_err)
            self._record_audit(
                tool_name=call.name,
                category=category,
                target=target,
                approval_status="not_required",
                status=AuditStatus.FAILED,
                duration_ms=elapsed_ms,
                failure_reason=safe_err,
                args=call.arguments,
            )
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error=safe_err,
                duration_ms=elapsed_ms,
            )
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
