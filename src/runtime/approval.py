"""Interactive terminal approval handler wired into src/desktop PermissionPolicy."""

from __future__ import annotations

from typing import Callable

from src.brain.http_utils import redact_secrets
from src.desktop.models import PermissionRequest, PolicyOutcome
from src.desktop.policy import ApprovalHandler

APPROVAL_PROMPT = "Allow J.A.R.V.I.S. to perform this action? [y/N] "


def make_terminal_approval_handler(
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    secrets: tuple[str, ...] = (),
) -> ApprovalHandler:
    """Create a terminal confirmation handler that never defaults to approval."""

    def _handle(request: PermissionRequest, outcome: PolicyOutcome) -> bool:
        args_summary = redact_secrets(str(request.args), secrets) if request.args else "{}"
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
            return False

        approved = reply.strip().lower() in ("y", "yes")
        if not approved:
            output_fn("Approval declined.")
        return approved

    return _handle


def always_deny_approval_handler() -> ApprovalHandler:
    """Non-interactive approval handler that declines all gated actions."""

    def _deny(_request: PermissionRequest, _outcome: PolicyOutcome) -> bool:
        return False

    return _deny
