"""Registers verified src/desktop (Hypruse 0.17.0) tools into ToolRegistry.

Separates read-only observation tools from policy-gated action tools.
Never exposes unrestricted shell execution, privilege escalation, or opt-in
clipboard access by default.
"""

from __future__ import annotations

from typing import Any, Callable

from src.brain.models import ToolSpec
from src.desktop import DesktopActions, DesktopObserver, DesktopResult, HypruseClient, PermissionPolicy
from src.desktop.models import PolicyDecision

from .tools import ToolExecutionResult, ToolRegistry

_WINDOW_MANAGE_ACTIONS = (
    "workspace",
    "focus_window",
    "move_window",
    "close_window",
    "fullscreen",
    "maximize",
    "toggle_floating",
    "toggle_pin",
    "place_window",
    "resize_window",
    "center_window",
    "toggle_special",
)


def _from_desktop_result(tool_name: str, result: DesktopResult) -> ToolExecutionResult:
    declined = bool(
        result.approval_required
        and result.policy is not None
        and result.policy.decision == PolicyDecision.REQUIRE_APPROVAL
    )
    error = result.error
    if declined and error:
        error = f"Approval required and not granted: {error}"
    return ToolExecutionResult(
        ok=result.ok,
        tool=tool_name,
        data=result.data,
        error=error,
        refused=result.refused,
        approval_required=result.approval_required,
        declined=declined,
    )


def register_desktop_tools(
    registry: ToolRegistry,
    *,
    observer: DesktopObserver | None = None,
    actions: DesktopActions | None = None,
    client: HypruseClient | None = None,
    policy: PermissionPolicy | None = None,
) -> tuple[DesktopObserver, DesktopActions]:
    """Attach verified observation and action tools to `registry`."""
    shared_client = client or HypruseClient()
    obs = observer or DesktopObserver(client=shared_client)
    act = actions or DesktopActions(client=shared_client, policy=policy or PermissionPolicy())

    def _obs(name: str, desc: str, params: dict[str, Any], fn: Callable[[dict[str, Any]], DesktopResult]) -> None:
        registry.register(
            ToolSpec(name=name, description=desc, parameters=params, category="observe"),
            lambda args, _n=name, _f=fn: _from_desktop_result(_n, _f(args)),
            is_action=False,
        )

    def _act(name: str, desc: str, params: dict[str, Any], fn: Callable[[dict[str, Any]], DesktopResult]) -> None:
        registry.register(
            ToolSpec(name=name, description=desc, parameters=params, category="action"),
            lambda args, _n=name, _f=fn: _from_desktop_result(_n, _f(args)),
            is_action=True,
        )

    # --- Observation tools (strictly read-only) ---
    _obs(
        "desktop_observe",
        "Inspect monitors, workspaces, open windows, active window, cursor, and layers.",
        {"type": "object", "properties": {}},
        lambda _a: obs.desktop(),
    )
    _obs(
        "desktop_screenshot",
        "Capture a screenshot of the focused monitor, a window, or a region.",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string", "description": "Window address or 'active'."},
                "region": {"type": "string", "description": "Region formatted x,y,WxH."},
                "scale": {"type": "number"},
                "stable": {"type": "boolean"},
                "lossless": {"type": "boolean"},
                "out": {"type": "string"},
            },
        },
        lambda a: obs.screenshot(
            window=a.get("window"),
            region=a.get("region"),
            scale=a.get("scale"),
            stable=bool(a.get("stable", False)),
            lossless=bool(a.get("lossless", False)),
            out=a.get("out"),
        ),
    )
    _obs(
        "desktop_ui",
        "Inspect a window's AT-SPI accessibility tree (roles, names, values, coordinates).",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "name": {"type": "string"},
                "include_all": {"type": "boolean"},
                "offset": {"type": "integer"},
            },
        },
        lambda a: obs.ui(
            window=a.get("window"),
            name=a.get("name"),
            include_all=bool(a.get("include_all", False)),
            offset=a.get("offset"),
        ),
    )
    _obs(
        "desktop_marks",
        "Capture a window with numbered accessible control overlays (JPEG output).",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "name": {"type": "string"},
                "out": {"type": "string", "description": "Output path ending in .jpg/.jpeg."},
            },
        },
        lambda a: obs.marks(window=a.get("window"), name=a.get("name"), out=a.get("out")),
    )
    _obs(
        "desktop_binds",
        "List decoded Hyprland compositor keybinds.",
        {"type": "object", "properties": {}},
        lambda _a: obs.binds(),
    )
    _obs(
        "desktop_wait_for",
        "Wait for a Hyprland compositor event or UI accessibility control.",
        {
            "type": "object",
            "required": ["event"],
            "properties": {
                "event": {"type": "string"},
                "match": {"type": "string"},
                "timeout": {"type": "integer"},
                "window": {"type": "string"},
                "gone": {"type": "boolean"},
            },
        },
        lambda a: obs.wait_for(
            a["event"],
            match=a.get("match"),
            timeout=int(a.get("timeout", 10)),
            window=a.get("window"),
            gone=bool(a.get("gone", False)),
        ),
    )

    # --- Action tools (policy-gated through DesktopActions + PermissionPolicy) ---
    _act(
        "desktop_launch",
        "Launch an ordinary desktop application (no sudo/root or privilege escalation).",
        {
            "type": "object",
            "required": ["command"],
            "properties": {
                "command": {"type": "array", "items": {"type": "string"}},
                "workspace": {"type": "string"},
                "wait": {"type": "integer"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.launch(
            a["command"],
            workspace=a.get("workspace"),
            wait=int(a.get("wait", 8)),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_click_ui",
        "Click, toggle, or set text/value on a named control via AT-SPI accessibility.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "mark": {"type": "integer"},
                "window": {"type": "string"},
                "index": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "double": {"type": "boolean"},
                "value": {},
                "text": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.click_ui(
            a.get("name"),
            mark=a.get("mark"),
            window=a.get("window"),
            index=a.get("index"),
            button=a.get("button", "left"),
            double=bool(a.get("double", False)),
            value=a.get("value"),
            text=a.get("text"),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_pointer_move",
        "Move the Wayland pointer to global logical coordinates (x, y).",
        {
            "type": "object",
            "required": ["x", "y"],
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "shot": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.pointer_move(
            int(a["x"]),
            int(a["y"]),
            shot=a.get("shot"),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_pointer_click",
        "Click at (x, y) or the current pointer position.",
        {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "double": {"type": "boolean"},
                "triple": {"type": "boolean"},
                "mods": {"type": "string"},
                "shot": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.pointer_click(
            a.get("x"),
            a.get("y"),
            button=a.get("button", "left"),
            double=bool(a.get("double", False)),
            triple=bool(a.get("triple", False)),
            mods=a.get("mods"),
            shot=a.get("shot"),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_pointer_scroll",
        "Scroll vertically (dy) and optionally horizontally (dx); pass window for background scroll.",
        {
            "type": "object",
            "required": ["dy"],
            "properties": {
                "dy": {"type": "integer"},
                "dx": {"type": "integer"},
                "window": {"type": "string"},
                "shot": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.pointer_scroll(
            int(a["dy"]),
            int(a.get("dx", 0)),
            window=a.get("window"),
            shot=a.get("shot"),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_keyboard_type",
        "Type unicode-safe text into the specified window.",
        {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "window": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.keyboard_type(
            str(a["text"]),
            window=a.get("window"),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_keyboard_key",
        "Send an application-level shortcut combo (e.g. 'ctrl+s', 'enter', 'F5').",
        {
            "type": "object",
            "required": ["combo"],
            "properties": {
                "combo": {"type": "string"},
                "window": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
            },
        },
        lambda a: act.keyboard_key(
            str(a["combo"]),
            window=a.get("window"),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
        ),
    )
    _act(
        "desktop_window_manage",
        "Manage Hyprland workspaces and windows (close_window requires approval for user windows).",
        {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": list(_WINDOW_MANAGE_ACTIONS)},
                "address": {"type": "string"},
                "workspace": {"type": "string"},
                "name": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "is_agent_window": {"type": "boolean"},
            },
        },
        lambda a: _dispatch_window_manage(act, a),
    )
    _act(
        "desktop_sequence",
        "Execute a multi-step Hypruse JSON sequence; every step is checked by PermissionPolicy.",
        {
            "type": "object",
            "required": ["steps"],
            "properties": {
                "steps": {"type": "array", "items": {"type": "object"}},
                "stop_on_change": {"type": "boolean"},
                "dry_run": {"type": "boolean"},
                "background": {"type": "boolean"},
                "is_agent_window": {"type": "boolean"},
            },
        },
        lambda a: act.sequence(
            a["steps"],
            stop_on_change=bool(a.get("stop_on_change", True)),
            dry_run=bool(a.get("dry_run", False)),
            background=a.get("background"),
            is_agent_window=bool(a.get("is_agent_window", False)),
        ),
    )

    return obs, act


def _dispatch_window_manage(act: DesktopActions, args: dict[str, Any]) -> DesktopResult:
    op = str(args.get("action") or "")
    addr = args.get("address")
    if op == "workspace":
        return act.hypr_workspace(args["workspace"])
    if op == "focus_window":
        return act.hypr_focus_window(str(addr))
    if op == "move_window":
        return act.hypr_move_window(str(addr), args["workspace"])
    if op == "close_window":
        return act.hypr_close_window(
            str(addr),
            is_agent_window=bool(args.get("is_agent_window", False)),
        )
    if op == "fullscreen":
        return act.hypr_fullscreen(addr)
    if op == "maximize":
        return act.hypr_maximize(addr)
    if op == "toggle_floating":
        return act.hypr_toggle_floating(addr)
    if op == "toggle_pin":
        return act.hypr_toggle_pin(addr)
    if op == "place_window":
        return act.hypr_place_window(str(addr), int(args["x"]), int(args["y"]))
    if op == "resize_window":
        return act.hypr_resize_window(str(addr), int(args["width"]), int(args["height"]))
    if op == "center_window":
        return act.hypr_center_window(str(addr))
    if op == "toggle_special":
        return act.hypr_toggle_special(args.get("name"))
    return DesktopResult(
        ok=False,
        operation="desktop_window_manage",
        exit_code=2,
        error=f"Unsupported window management action '{op}'.",
    )
