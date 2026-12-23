"""Interactive terminal approval handler wired into PermissionPolicy and AuditStore."""

from __future__ import annotations

from typing import Callable

from src.audit import AuditStatus, AuditStore, sanitize_for_audit
from src.desktop.models import PermissionRequest, PolicyOutcome
from src.desktop.policy import ApprovalHandler

APPROVAL_PROMPT = "Allow J.A.R.V.I.S. to perform this action? [y/N] "


def _audit_approval(
    audit_store: AuditStore | None,
    request: PermissionRequest,
    outcome: PolicyOutcome,
    *,
    approved: bool,
    reason: str,
) -> None:
    if audit_store is None:
        return
    audit_store.record_safely(
        tool_name=request.action,
        action_name=request.action,
        category=outcome.category.value,
        target=str(request.args.get("address") or request.args.get("name") or ""),
        approval_status="approved" if approved else "declined",
        status=AuditStatus.APPROVED if approved else AuditStatus.DECLINED,
        summary=reason,
        failure_reason=None if approved else reason,
        metadata={"args": request.args},
    )


def make_terminal_approval_handler(
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    secrets: tuple[str, ...] = (),
    audit_store: AuditStore | None = None,
) -> ApprovalHandler:
    """Create a terminal confirmation handler that never defaults to approval."""

    def _handle(request: PermissionRequest, outcome: PolicyOutcome) -> bool:
        args_summary = str(sanitize_for_audit(request.args, extra_secrets=secrets)) if request.args else "{}"
        output_fn("")
        output_fn("=== Approval Required ===")
        output_fn(f"Action:   {request.action}")
        output_fn(f"Category: {outcome.category.value}")
        output_fn(f"Reason:   {outcome.reason}")
        output_fn(f"Details:  {args_summary}")
        try:
            reply = input_fn(APPROVAL_PROMPT)
        except (EOFError, KeyboardInterrupt):
            output_fn("Approval declined (input interrupted).")
            _audit_approval(
                audit_store,
                request,
                outcome,
                approved=False,
                reason="Approval declined (input interrupted).",
            )
            return False

        approved = reply.strip().lower() in ("y", "yes")
        if not approved:
            output_fn("Approval declined.")
        _audit_approval(
            audit_store,
            request,
            outcome,
            approved=approved,
            reason="User approved via terminal." if approved else "User declined via terminal.",
        )
        return approved

    return _handle


def always_deny_approval_handler(
    *,
    audit_store: AuditStore | None = None,
) -> ApprovalHandler:
    """Non-interactive approval handler that declines all gated actions."""

    def _deny(request: PermissionRequest, outcome: PolicyOutcome) -> bool:
        _audit_approval(
            audit_store,
            request,
            outcome,
            approved=False,
            reason="Declined automatically (non-interactive mode).",
        )
        return False

    return _deny
