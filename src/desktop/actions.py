"""Permission-gated desktop action operations backed by Hypruse 0.17.0."""

from __future__ import annotations

import json
from typing import Any, Literal, Sequence

from .hypruse_client import HypruseClient
from .models import (
    ActionCategory,
    DesktopResult,
    HypruseExitCode,
    PermissionRequest,
    PolicyDecision,
)
from .policy import PermissionPolicy

Button = Literal["left", "right", "middle"]
ThenView = Literal["none", "desktop", "ui", "screenshot"]


class DesktopActions:
    """Mutating desktop operations gated through PermissionPolicy."""

    def __init__(
        self,
        client: HypruseClient | None = None,
        policy: PermissionPolicy | None = None,
    ) -> None:
        self._client = client or HypruseClient()
        self._policy = policy or PermissionPolicy()

    def _gate(
        self,
        operation: str,
        request: PermissionRequest,
    ) -> DesktopResult | None:
        allowed, outcome = self._policy.authorize(request)
        if allowed:
            return None
        return DesktopResult(
            ok=False,
            operation=operation,
            exit_code=int(HypruseExitCode.REFUSED),
            error=outcome.reason,
            refused=True,
            approval_required=(outcome.decision == PolicyDecision.REQUIRE_APPROVAL),
            policy=outcome,
        )

    def _append_common_flags(
        self,
        args: list[str],
        *,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
    ) -> None:
        if then and then != "none":
            args.extend(["--then", then])
        if dry_run:
            args.append("--dry-run")
        if allow_auth:
            args.append("--allow-auth")
        if background is True:
            args.append("--background")
        elif background is False:
            args.append("--foreground")

    def launch(
        self,
        command: Sequence[str],
        *,
        workspace: str | int | None = None,
        wait: int = 8,
        dry_run: bool = False,
        background: bool | None = None,
        category_hint: ActionCategory | None = None,
    ) -> DesktopResult:
        """Start an application and return its opened window metadata."""
        cmd_list = [str(part) for part in command]
        blocked = self._gate(
            "launch",
            PermissionRequest(
                action="launch",
                args={"command": cmd_list, "workspace": workspace},
                category_hint=category_hint,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["launch", "--wait", str(max(1, min(30, int(wait))))]
        if workspace is not None:
            args.extend(["--workspace", str(workspace)])
        if dry_run:
            args.append("--dry-run")
        if background is True:
            args.append("--background")
        elif background is False:
            args.append("--foreground")
        args.append("--")
        args.extend(cmd_list)
        return self._client.run_verb("launch", args, timeout=float(wait + 10))

    def click_ui(
        self,
        name: str | None = None,
        *,
        mark: int | None = None,
        window: str | None = None,
        index: int | None = None,
        button: Button = "left",
        double: bool = False,
        value: str | int | float | None = None,
        text: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
        context: str = "",
        category_hint: ActionCategory | None = None,
    ) -> DesktopResult:
        """Click or update a control via the AT-SPI accessibility tree or marks."""
        if name is None and mark is None:
            return DesktopResult(
                ok=False,
                operation="click_ui",
                exit_code=int(HypruseExitCode.USAGE),
                error="Either 'name' or 'mark' must be provided.",
            )

        blocked = self._gate(
            "click_ui",
            PermissionRequest(
                action="click_ui",
                args={"name": name, "mark": mark, "text": text, "window": window},
                context=context,
                allow_auth=allow_auth,
                category_hint=category_hint,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["click_ui"]
        if name is not None:
            args.append(name)
        if mark is not None:
            args.extend(["--mark", str(mark)])
        if window:
            args.extend(["--window", window])
        if index is not None:
            args.extend(["--index", str(index)])
        if button != "left":
            args.extend(["--button", button])
        if double:
            args.append("--double")
        if value is not None:
            args.extend(["--value", str(value)])
        if text is not None:
            args.extend(["--text", text])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("click_ui", args)

    def pointer_move(
        self,
        x: int,
        y: int,
        *,
        shot: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
    ) -> DesktopResult:
        """Move the real Wayland pointer to global logical coordinates (x, y)."""
        blocked = self._gate(
            "pointer_move",
            PermissionRequest(
                action="pointer_move",
                args={"x": x, "y": y, "shot": shot},
                allow_auth=allow_auth,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["pointer", "move", str(x), str(y)]
        if shot:
            args.extend(["--shot", shot])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("pointer_move", args)

    def pointer_click(
        self,
        x: int | None = None,
        y: int | None = None,
        *,
        button: Button = "left",
        double: bool = False,
        triple: bool = False,
        mods: str | None = None,
        shot: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
        context: str = "",
        category_hint: ActionCategory | None = None,
    ) -> DesktopResult:
        """Click at (x, y) or current cursor position."""
        blocked = self._gate(
            "pointer_click",
            PermissionRequest(
                action="pointer_click",
                args={"x": x, "y": y, "button": button, "double": double, "triple": triple},
                context=context,
                allow_auth=allow_auth,
                category_hint=category_hint,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["pointer", "click"]
        if x is not None and y is not None:
            args.extend([str(x), str(y)])
        if button != "left":
            args.extend(["--button", button])
        if double:
            args.append("--double")
        if triple:
            args.append("--triple")
        if mods:
            args.extend(["--mods", mods])
        if shot:
            args.extend(["--shot", shot])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("pointer_click", args)

    def pointer_drag(
        self,
        x: int,
        y: int,
        to_x: int,
        to_y: int,
        *,
        button: Button = "left",
        mods: str | None = None,
        shot: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
    ) -> DesktopResult:
        """Drag from (x, y) to (to_x, to_y)."""
        blocked = self._gate(
            "pointer_drag",
            PermissionRequest(
                action="pointer_drag",
                args={"x": x, "y": y, "to_x": to_x, "to_y": to_y, "button": button},
                allow_auth=allow_auth,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["pointer", "drag", str(x), str(y), str(to_x), str(to_y)]
        if button != "left":
            args.extend(["--button", button])
        if mods:
            args.extend(["--mods", mods])
        if shot:
            args.extend(["--shot", shot])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("pointer_drag", args)

    def pointer_scroll(
        self,
        dy: int,
        dx: int = 0,
        *,
        at: tuple[int, int] | None = None,
        window: str | None = None,
        mods: str | None = None,
        shot: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
    ) -> DesktopResult:
        """Scroll vertically (dy) and optionally horizontally (dx).

        Passing `window` uses accessibility scroll in background mode without
        moving the real cursor.
        """
        blocked = self._gate(
            "pointer_scroll",
            PermissionRequest(
                action="pointer_scroll",
                args={"dy": dy, "dx": dx, "at": at, "window": window},
                allow_auth=allow_auth,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["pointer", "scroll", str(dy)]
        if dx:
            args.append(str(dx))
        if at is not None:
            args.extend(["--at", str(at[0]), str(at[1])])
        if window:
            args.extend(["--window", window])
        if mods:
            args.extend(["--mods", mods])
        if shot:
            args.extend(["--shot", shot])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("pointer_scroll", args)

    def keyboard_type(
        self,
        text: str,
        *,
        window: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
        context: str = "",
        category_hint: ActionCategory | None = None,
    ) -> DesktopResult:
        """Type unicode-safe text into the specified window (strongly recommended)."""
        blocked = self._gate(
            "keyboard_type",
            PermissionRequest(
                action="keyboard_type",
                args={"text": text, "window": window},
                context=context,
                allow_auth=allow_auth,
                category_hint=category_hint,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["keyboard", "type", text]
        if window:
            args.extend(["--window", window])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("keyboard_type", args)

    def keyboard_key(
        self,
        combo: str,
        *,
        window: str | None = None,
        then: ThenView | None = None,
        dry_run: bool = False,
        allow_auth: bool = False,
        background: bool | None = None,
        context: str = "",
        category_hint: ActionCategory | None = None,
    ) -> DesktopResult:
        """Send an app-level key combination (e.g. 'ctrl+s', 'enter', 'F5')."""
        blocked = self._gate(
            "keyboard_key",
            PermissionRequest(
                action="keyboard_key",
                args={"combo": combo, "window": window},
                context=context,
                allow_auth=allow_auth,
                category_hint=category_hint,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["keyboard", "key", combo]
        if window:
            args.extend(["--window", window])
        self._append_common_flags(
            args, then=then, dry_run=dry_run, allow_auth=allow_auth, background=background
        )
        return self._client.run_verb("keyboard_key", args)

    def hypr_workspace(self, workspace: str | int) -> DesktopResult:
        """Switch to a Hyprland workspace."""
        return self._hypr_op("hypr_workspace", ["workspace", str(workspace)])

    def hypr_focus_window(self, address: str) -> DesktopResult:
        """Focus a window by address."""
        return self._hypr_op("hypr_focus_window", ["focus_window", address])

    def hypr_move_window(self, address: str, workspace: str | int) -> DesktopResult:
        """Move a window silently to another workspace."""
        return self._hypr_op("hypr_move_window", ["move_window", address, str(workspace)])

    def hypr_close_window(
        self,
        address: str,
        *,
        is_agent_window: bool = False,
    ) -> DesktopResult:
        """Close a window. User windows require explicit approval."""
        blocked = self._gate(
            "hypr_close_window",
            PermissionRequest(
                action="hypr_close_window",
                args={"address": address},
                is_agent_window=is_agent_window,
            ),
        )
        if blocked is not None:
            return blocked
        return self._client.run_verb("hypr_close_window", ["hypr", "close_window", address])

    def hypr_toggle_floating(self, address: str | None = None) -> DesktopResult:
        args = ["toggle_floating"] + ([address] if address else [])
        return self._hypr_op("hypr_toggle_floating", args)

    def hypr_fullscreen(self, address: str | None = None) -> DesktopResult:
        args = ["fullscreen"] + ([address] if address else [])
        return self._hypr_op("hypr_fullscreen", args)

    def hypr_maximize(self, address: str | None = None) -> DesktopResult:
        args = ["maximize"] + ([address] if address else [])
        return self._hypr_op("hypr_maximize", args)

    def hypr_toggle_pin(self, address: str | None = None) -> DesktopResult:
        args = ["toggle_pin"] + ([address] if address else [])
        return self._hypr_op("hypr_toggle_pin", args)

    def hypr_place_window(self, address: str, x: int, y: int) -> DesktopResult:
        return self._hypr_op("hypr_place_window", ["place_window", address, str(x), str(y)])

    def hypr_resize_window(self, address: str, width: int, height: int) -> DesktopResult:
        return self._hypr_op(
            "hypr_resize_window",
            ["resize_window", address, str(width), str(height)],
        )

    def hypr_center_window(self, address: str) -> DesktopResult:
        return self._hypr_op("hypr_center_window", ["center_window", address])

    def hypr_toggle_special(self, name: str | None = None) -> DesktopResult:
        args = ["toggle_special"] + ([name] if name else [])
        return self._hypr_op("hypr_toggle_special", args)

    def use_bind(
        self,
        combo: str,
        *,
        then: ThenView | None = None,
        dry_run: bool = False,
    ) -> DesktopResult:
        """Invoke a compositor keybind.

        Note: On Hyprland 0.57.2 with Lua config, all binds are Lua binds and
        Hyprland exposes no IPC API to invoke them; Hypruse returns exit 1.
        """
        args = ["use_bind", combo]
        self._append_common_flags(args, then=then, dry_run=dry_run)
        return self._client.run_verb("use_bind", args)

    def sequence(
        self,
        steps: Sequence[dict[str, Any]],
        *,
        stop_on_change: bool = True,
        then: ThenView | None = None,
        dry_run: bool = False,
        background: bool | None = None,
        is_agent_window: bool = False,
    ) -> DesktopResult:
        """Run a multi-step Hypruse JSON sequence after gating every step."""
        blocked = self._gate(
            "sequence",
            PermissionRequest(
                action="sequence",
                args={"steps": list(steps)},
                is_agent_window=is_agent_window,
            ),
        )
        if blocked is not None:
            return blocked

        args = ["sequence", json.dumps(list(steps))]
        if not stop_on_change:
            args.append("--no-stop-on-change")
        self._append_common_flags(args, then=then, dry_run=dry_run, background=background)
        return self._client.run_verb("sequence", args, timeout=30.0)

    def clipboard_read(self) -> DesktopResult:
        """Read clipboard text (requires policy approval AND HYPRUSE_CLIPBOARD=1)."""
        blocked = self._gate(
            "clipboard_read",
            PermissionRequest(action="clipboard_read"),
        )
        if blocked is not None:
            return blocked
        return self._client.run_verb("clipboard_read", ["clipboard", "read"])

    def clipboard_write(self, text: str, *, dry_run: bool = False) -> DesktopResult:
        """Replace clipboard text (requires policy approval AND HYPRUSE_CLIPBOARD=1)."""
        blocked = self._gate(
            "clipboard_write",
            PermissionRequest(action="clipboard_write", args={"length": len(text)}),
        )
        if blocked is not None:
            return blocked
        args = ["clipboard", "write", text]
        if dry_run:
            args.append("--dry-run")
        return self._client.run_verb("clipboard_write", args)

    def _hypr_op(self, operation: str, subargs: list[str]) -> DesktopResult:
        blocked = self._gate(
            operation,
            PermissionRequest(action=operation, args={"subargs": subargs}),
        )
        if blocked is not None:
            return blocked
        return self._client.run_verb(operation, ["hypr", *subargs])
