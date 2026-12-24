"""Permission policy for J.A.R.V.I.S desktop actions.

Ordinary desktop operations (observation, launching apps, clicking, typing,
scrolling, window arrangement) are allowed without repeated confirmation.
Destructive actions, purchases, sending messages, credential access, clipboard
access, and system-wide changes require explicit approval. Unrestricted root
or privilege-escalation commands are denied outright.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable

from .models import ActionCategory, PermissionRequest, PolicyDecision, PolicyOutcome

ApprovalHandler = Callable[[PermissionRequest, PolicyOutcome], bool]

# Binaries that perform privilege escalation — always denied through launch.
_PRIVILEGE_ESCALATION_BINS = frozenset({
    "sudo",
    "doas",
    "pkexec",
    "su",
    "run0",
    "sudoedit",
})

# Binaries that perform system-wide package or service modifications.
_SYSTEM_CHANGE_BINS = frozenset({
    "pacman",
    "yay",
    "paru",
    "systemctl",
    "modprobe",
    "usermod",
    "userdel",
    "groupmod",
    "mkfs",
    "fdisk",
    "parted",
    "dd",
    "grub-install",
    "bootctl",
    "ufw",
    "iptables",
    "nft",
})

# Patterns indicating potentially destructive shell/text actions.
_DESTRUCTIVE_TEXT_RE = re.compile(
    r"\b(rm\s+-[a-z]*r[a-z]*f|rm\s+--no-preserve-root|shred\b|wipefs\b|mkfs\b|dd\s+if=|git\s+push\s+--force|git\s+reset\s+--hard)\b",
    re.IGNORECASE,
)

# Protected system or desktop-config paths.
_PROTECTED_PATH_RE = re.compile(
    r"(^|\s)(/etc/|/boot/|/usr/|~/.config/hypr|/home/[^/]+/\.config/hypr)",
    re.IGNORECASE,
)

# Standard executable locations for ordinary desktop applications launched by full path.
_STANDARD_APP_BIN_RE = re.compile(r"^/usr/(?:local/)?bin/[^/\s]+$")

# Sensitive UI control labels (approximate heuristic; can be overridden via category_hint).
_PURCHASE_LABEL_RE = re.compile(
    r"\b(buy now|place order|complete purchase|confirm payment|pay now|checkout|subscribe|charge card)\b",
    re.IGNORECASE,
)
_SEND_LABEL_RE = re.compile(
    r"\b(send message|send email|send now|post reply|publish|submit order|tweet)\b",
    re.IGNORECASE,
)
_DESTRUCTIVE_LABEL_RE = re.compile(
    r"\b(delete permanently|empty trash|format drive|factory reset|uninstall|erase all|remove account|delete account)\b",
    re.IGNORECASE,
)
_CREDENTIAL_LABEL_RE = re.compile(
    r"\b(password|passphrase|api key|secret key|private key|seed phrase|recovery code|2fa code|one-time password|otp)\b",
    re.IGNORECASE,
)

_APPROVAL_REQUIRED_CATEGORIES = frozenset({
    ActionCategory.WINDOW_DESTRUCTIVE,
    ActionCategory.DESTRUCTIVE,
    ActionCategory.PURCHASE,
    ActionCategory.SEND_MESSAGE,
    ActionCategory.CREDENTIAL_ACCESS,
    ActionCategory.SYSTEM_CHANGE,
    ActionCategory.CLIPBOARD,
})

_OBSERVE_ACTIONS = frozenset({
    "desktop",
    "screenshot",
    "zoom",
    "ui",
    "marks",
    "binds",
    "wait_for",
})

_DECISION_SEVERITY = {
    PolicyDecision.ALLOW: 0,
    PolicyDecision.REQUIRE_APPROVAL: 1,
    PolicyDecision.DENY: 2,
}


class PermissionPolicy:
    """Evaluates whether a requested desktop action may execute."""

    def __init__(self, approval_handler: ApprovalHandler | None = None) -> None:
        self._approval_handler = approval_handler

    def evaluate(self, request: PermissionRequest) -> PolicyOutcome:
        """Return a PolicyOutcome without executing the action."""
        action = request.action.strip().lower()

        if action in _OBSERVE_ACTIONS and request.category_hint is None:
            return PolicyOutcome(
                PolicyDecision.ALLOW,
                ActionCategory.OBSERVE,
                "Read-only observation operation.",
            )

        if request.allow_auth:
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.CREDENTIAL_ACCESS,
                "Overriding authentication-prompt protection requires explicit approval.",
            )

        if request.category_hint is not None:
            if request.category_hint == ActionCategory.PRIVILEGE_ESCALATION:
                return PolicyOutcome(
                    PolicyDecision.DENY,
                    ActionCategory.PRIVILEGE_ESCALATION,
                    "Unrestricted root or privilege-escalation actions are denied.",
                )
            if request.category_hint in _APPROVAL_REQUIRED_CATEGORIES:
                return PolicyOutcome(
                    PolicyDecision.REQUIRE_APPROVAL,
                    request.category_hint,
                    f"Action categorized as '{request.category_hint.value}' requires approval.",
                )

        if action in ("clipboard_read", "clipboard_write", "clipboard"):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.CLIPBOARD,
                "Clipboard contents may hold credentials; explicit approval required.",
            )

        if action == "launch":
            return self._evaluate_launch(request)

        if action == "hypr_close_window":
            if request.is_agent_window:
                return PolicyOutcome(
                    PolicyDecision.ALLOW,
                    ActionCategory.ORDINARY,
                    "Closing an agent-owned disposable window is allowed.",
                )
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.WINDOW_DESTRUCTIVE,
                "Closing a user window may discard unsaved work; explicit approval required.",
            )

        if action == "click_ui":
            return self._evaluate_ui_label(request)

        if action in ("keyboard_type", "keyboard_key"):
            return self._evaluate_keyboard(request)

        if action == "sequence":
            return self._evaluate_sequence(request)

        return PolicyOutcome(
            PolicyDecision.ALLOW,
            ActionCategory.ORDINARY,
            "Ordinary desktop control operation.",
        )

    def consult_approval(self, request: PermissionRequest, outcome: PolicyOutcome) -> bool:
        """Consult the configured approval handler for a REQUIRE_APPROVAL outcome."""
        if outcome.decision != PolicyDecision.REQUIRE_APPROVAL:
            return outcome.decision == PolicyDecision.ALLOW
        if self._approval_handler is None:
            return False
        return bool(self._approval_handler(request, outcome))

    def authorize(self, request: PermissionRequest) -> tuple[bool, PolicyOutcome]:
        """Evaluate and, if approval is required, consult the approval handler."""
        outcome = self.evaluate(request)
        if outcome.decision == PolicyDecision.ALLOW:
            return True, outcome
        if outcome.decision == PolicyDecision.DENY:
            return False, outcome
        return self.consult_approval(request, outcome), outcome

    def _evaluate_launch(self, request: PermissionRequest) -> PolicyOutcome:
        command = request.args.get("command") or []
        if not command:
            return PolicyOutcome(
                PolicyDecision.DENY,
                ActionCategory.DESTRUCTIVE,
                "Refusing empty launch command.",
            )

        exe_raw = str(command[0])
        exe = os.path.basename(exe_raw).lower()
        joined = " ".join(str(part) for part in command)
        args_joined = " ".join(str(part) for part in command[1:])

        if exe in _PRIVILEGE_ESCALATION_BINS:
            return PolicyOutcome(
                PolicyDecision.DENY,
                ActionCategory.PRIVILEGE_ESCALATION,
                f"Launching privilege-escalation tool '{exe}' is denied.",
            )

        is_standard_bin = (
            exe_raw == os.path.normpath(exe_raw)
            and bool(_STANDARD_APP_BIN_RE.match(exe_raw))
        )
        protected_exe = not is_standard_bin and bool(_PROTECTED_PATH_RE.search(exe_raw))
        protected_args = bool(args_joined and _PROTECTED_PATH_RE.search(args_joined))

        if exe in _SYSTEM_CHANGE_BINS or protected_exe or protected_args:
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.SYSTEM_CHANGE,
                f"Command '{exe}' may perform system-wide or config changes; approval required.",
            )

        if _DESTRUCTIVE_TEXT_RE.search(joined):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.DESTRUCTIVE,
                "Command matches destructive operation pattern; approval required.",
            )

        return PolicyOutcome(
            PolicyDecision.ALLOW,
            ActionCategory.ORDINARY,
            f"Launching ordinary application '{exe}'.",
        )

    def _evaluate_ui_label(self, request: PermissionRequest) -> PolicyOutcome:
        label = str(request.args.get("name") or "")
        text = str(request.args.get("text") or "")
        combined = f"{label} {request.context}".strip()

        if _PURCHASE_LABEL_RE.search(combined):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.PURCHASE,
                f"UI control '{label}' looks like a purchase/payment action.",
            )
        if _SEND_LABEL_RE.search(combined):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.SEND_MESSAGE,
                f"UI control '{label}' looks like sending/publishing content.",
            )
        if _DESTRUCTIVE_LABEL_RE.search(combined):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.DESTRUCTIVE,
                f"UI control '{label}' looks destructive.",
            )
        if _CREDENTIAL_LABEL_RE.search(combined):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.CREDENTIAL_ACCESS,
                f"UI control '{label}' involves credentials or secrets.",
            )
        if text and _DESTRUCTIVE_TEXT_RE.search(text):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.DESTRUCTIVE,
                "Text being set matches a destructive command pattern.",
            )
        return PolicyOutcome(
            PolicyDecision.ALLOW,
            ActionCategory.ORDINARY,
            "Ordinary UI control interaction.",
        )

    def _evaluate_keyboard(self, request: PermissionRequest) -> PolicyOutcome:
        text = str(request.args.get("text") or "")
        if text and _DESTRUCTIVE_TEXT_RE.search(text):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.DESTRUCTIVE,
                "Typed text matches a destructive command pattern; approval required.",
            )
        if text and _PROTECTED_PATH_RE.search(text):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.SYSTEM_CHANGE,
                "Typed text references a protected system or Hyprland config path.",
            )
        if request.context and _CREDENTIAL_LABEL_RE.search(request.context):
            return PolicyOutcome(
                PolicyDecision.REQUIRE_APPROVAL,
                ActionCategory.CREDENTIAL_ACCESS,
                "Keyboard context involves credentials or secrets.",
            )
        return PolicyOutcome(
            PolicyDecision.ALLOW,
            ActionCategory.ORDINARY,
            "Ordinary keyboard input.",
        )

    def _evaluate_sequence(self, request: PermissionRequest) -> PolicyOutcome:
        steps: list[dict[str, Any]] = request.args.get("steps") or []
        worst = PolicyOutcome(
            PolicyDecision.ALLOW,
            ActionCategory.ORDINARY,
            "All sequence steps are ordinary desktop operations.",
        )
        for step in steps:
            op = str(step.get("op") or "").lower()
            action = op
            args: dict[str, Any] = dict(step)
            if op == "hypr":
                sub = str(step.get("action") or "").lower()
                action = f"hypr_{sub}" if sub else "hypr"
            elif op == "keyboard":
                sub = str(step.get("action") or "").lower()
                action = f"keyboard_{sub}" if sub else "keyboard"
            elif op == "clipboard":
                sub = str(step.get("action") or "").lower()
                action = f"clipboard_{sub}" if sub else "clipboard"
            sub_req = PermissionRequest(
                action=action,
                args=args,
                context=request.context,
                allow_auth=bool(step.get("allow_auth", False)),
                is_agent_window=request.is_agent_window,
            )
            outcome = self.evaluate(sub_req)
            if _DECISION_SEVERITY[outcome.decision] > _DECISION_SEVERITY[worst.decision]:
                worst = outcome
            if worst.decision == PolicyDecision.DENY:
                break
        return worst
