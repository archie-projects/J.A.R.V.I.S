"""Grounded application launcher using AppRegistry, DesktopActions, and DesktopObserver."""

from __future__ import annotations

import os
from typing import Any

from src.desktop import DesktopActions, DesktopObserver
from src.desktop.models import PolicyDecision

from .models import AppEntry, OpenAppOutcome
from .parser import build_launch_argv
from .registry import AppRegistry


def _extract_windows(desktop_data: Any) -> list[dict[str, Any]]:
    if not isinstance(desktop_data, dict):
        return []
    wins = desktop_data.get("windows")
    if isinstance(wins, list):
        return [w for w in wins if isinstance(w, dict)]
    return []


def _window_workspace(win: dict[str, Any]) -> str:
    ws = win.get("workspace")
    if isinstance(ws, dict):
        return str(ws.get("name") or ws.get("id") or "")
    return str(ws or "")


def _window_matches_app(win: dict[str, Any], entry: AppEntry) -> bool:
    """Return True if a Hyprland window plausibly belongs to `entry`."""
    candidates = [
        str(win.get("class") or ""),
        str(win.get("initialClass") or ""),
        str(win.get("title") or ""),
        str(win.get("initialTitle") or ""),
    ]
    hay = " ".join(candidates).lower()
    if not hay.strip():
        return False

    needles: list[str] = []
    if entry.startup_wm_class:
        needles.append(entry.startup_wm_class.lower())
    exe_base = os.path.basename(entry.executable).lower()
    if len(exe_base) >= 3:
        needles.append(exe_base)
        if "-" in exe_base:
            head = exe_base.split("-", 1)[0]
            if len(head) >= 3:
                needles.append(head)
    stem = entry.desktop_id.lower()
    if len(stem) >= 3:
        needles.append(stem)
    name_first = entry.name.lower().split()[0] if entry.name.strip() else ""
    if len(name_first) >= 3:
        needles.append(name_first)

    return any(n in hay for n in needles)


def _find_verified_window(
    observer: DesktopObserver,
    entry: AppEntry,
    *,
    before_addresses: set[str],
    launch_data: Any,
    launch_ok: bool = True,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Verify via `DesktopObserver.desktop()` whether a real matching window exists."""
    obs_res = observer.desktop()
    windows = _extract_windows(obs_res.data) if obs_res.ok else []

    # 1. Prefer a brand-new window matching `entry`.
    for win in windows:
        addr = str(win.get("address") or "")
        if addr and addr not in before_addresses and _window_matches_app(win, entry):
            return win, windows

    # 2. If `hypruse launch` reported a specific window address, verify it exists.
    if isinstance(launch_data, dict):
        reported_win = launch_data.get("window")
        reported_addr = ""
        if isinstance(reported_win, dict):
            reported_addr = str(reported_win.get("address") or "")
        elif launch_data.get("address"):
            reported_addr = str(launch_data.get("address") or "")
        if reported_addr:
            for win in windows:
                if str(win.get("address") or "") == reported_addr:
                    return win, windows

    # 3. Single-instance apps may reuse an existing window when launch succeeded.
    if launch_ok:
        for win in windows:
            if _window_matches_app(win, entry):
                return win, windows

    return None, windows


def open_app(
    name: str,
    *,
    workspace: str | int | None = None,
    url: str | None = None,
    wait: int = 10,
    background: bool | None = None,
    registry: AppRegistry,
    observer: DesktopObserver,
    actions: DesktopActions,
) -> OpenAppOutcome:
    """Resolve `name`, launch via policy-gated Hypruse, and verify its actual window."""
    query = (name or "").strip()
    ws_str = str(workspace).strip() if workspace is not None and str(workspace).strip() else None

    if not query:
        return OpenAppOutcome(ok=False, query=query, error="Application name must not be empty.")

    entry = registry.find_app(query)
    if entry is None:
        return OpenAppOutcome(
            ok=False,
            query=query,
            workspace=ws_str,
            url=url,
            error=f"Application '{query}' was not found in installed desktop entries.",
            suggestions=tuple(registry.suggest(query)),
        )

    if not entry.available:
        return OpenAppOutcome(
            ok=False,
            query=query,
            app_name=entry.name,
            desktop_id=entry.desktop_id,
            workspace=ws_str,
            url=url,
            error=(
                f"Found desktop entry '{entry.name}' ({entry.desktop_id}), "
                f"but executable '{entry.executable}' is not available."
            ),
        )

    try:
        argv = build_launch_argv(entry, url=url)
    except ValueError as exc:
        return OpenAppOutcome(
            ok=False,
            query=query,
            app_name=entry.name,
            desktop_id=entry.desktop_id,
            workspace=ws_str,
            url=url,
            error=str(exc),
        )

    before_res = observer.desktop()
    before_addrs = {
        str(w.get("address") or "")
        for w in _extract_windows(before_res.data)
        if w.get("address")
    }

    launch_res = actions.launch(
        argv,
        workspace=ws_str,
        wait=max(1, min(30, int(wait))),
        background=background,
    )

    if launch_res.refused:
        declined = bool(
            launch_res.approval_required
            and launch_res.policy is not None
            and launch_res.policy.decision == PolicyDecision.REQUIRE_APPROVAL
        )
        return OpenAppOutcome(
            ok=False,
            query=query,
            app_name=entry.name,
            desktop_id=entry.desktop_id,
            command=tuple(argv),
            workspace=ws_str,
            url=url,
            refused=True,
            approval_required=launch_res.approval_required,
            declined=declined,
            error=launch_res.error or f"Permission policy refused launching '{entry.name}'.",
        )

    verified_win, _ = _find_verified_window(
        observer,
        entry,
        before_addresses=before_addrs,
        launch_data=launch_res.data,
        launch_ok=bool(launch_res.ok),
    )

    if verified_win is None:
        return OpenAppOutcome(
            ok=False,
            query=query,
            app_name=entry.name,
            desktop_id=entry.desktop_id,
            command=tuple(argv),
            workspace=ws_str,
            url=url,
            launched=bool(launch_res.ok),
            window_verified=False,
            workspace_verified=False if ws_str else None,
            partial=False,
            error=(
                launch_res.error
                or f"Launched '{entry.name}', but no matching window appeared in DesktopObserver."
            ),
        )

    actual_ws = _window_workspace(verified_win)
    ws_verified: bool | None = None
    partial = False
    error: str | None = None
    if ws_str is not None:
        ws_verified = actual_ws == ws_str or actual_ws.lower() == ws_str.lower()
        if not ws_verified:
            partial = True
            error = (
                f"'{entry.name}' window appeared on workspace '{actual_ws or '?'}', "
                f"not requested workspace '{ws_str}'."
            )

    summary_win = {
        "address": verified_win.get("address"),
        "class": verified_win.get("class"),
        "title": verified_win.get("title"),
        "workspace": actual_ws,
    }
    return OpenAppOutcome(
        ok=not partial,
        query=query,
        app_name=entry.name,
        desktop_id=entry.desktop_id,
        command=tuple(argv),
        workspace=ws_str,
        url=url,
        launched=True,
        window_verified=True,
        workspace_verified=ws_verified,
        partial=partial,
        window=summary_win,
        error=error,
    )
