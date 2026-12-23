"""Strictly read-only desktop observation operations backed by Hypruse."""

from __future__ import annotations

from typing import Literal

from .hypruse_client import HypruseClient
from .models import DesktopResult

WaitEvent = Literal[
    "window_open",
    "window_close",
    "workspace",
    "title_change",
    "layer_open",
    "layer_close",
    "urgent",
    "screencast",
    "scratchpad",
    "fullscreen",
    "monitor_added",
    "monitor_removed",
    "keyboard_layout",
    "config_reload",
    "ui",
]


class DesktopObserver:
    """Observation-only interface. Contains zero mutating or input verbs."""

    def __init__(self, client: HypruseClient | None = None) -> None:
        self._client = client or HypruseClient()

    def doctor(self) -> DesktopResult:
        """Run `hypruse doctor` diagnostics (plain text, exit 0 when healthy)."""
        return self._client.run_verb("doctor", ["doctor"])

    def desktop(self) -> DesktopResult:
        """Return monitors, workspaces, windows, active window, cursor, and layers."""
        return self._client.run_verb("desktop", ["desktop"])

    def screenshot(
        self,
        *,
        window: str | None = None,
        region: str | None = None,
        scale: float | None = None,
        stable: bool = False,
        lossless: bool = False,
        out: str | None = None,
    ) -> DesktopResult:
        """Capture the focused monitor, a specific window, or a region."""
        args = ["screenshot"]
        if window:
            args.extend(["--window", window])
        if region:
            args.extend(["--region", region])
        if scale is not None:
            args.extend(["--scale", str(scale)])
        if stable:
            args.append("--stable")
        if lossless:
            args.append("--lossless")
        if out:
            args.extend(["--out", out])
        return self._client.run_verb("screenshot", args)

    def zoom(
        self,
        x: int,
        y: int,
        *,
        shot: str | None = None,
        size: str | None = None,
        window: str | None = None,
        stable: bool = False,
        lossless: bool = False,
        out: str | None = None,
    ) -> DesktopResult:
        """Native-resolution recapture around a point (or pixel coords of `--shot`)."""
        args = ["zoom", str(x), str(y)]
        if shot:
            args.extend(["--shot", shot])
        if size:
            args.extend(["--size", size])
        if window:
            args.extend(["--window", window])
        if stable:
            args.append("--stable")
        if lossless:
            args.append("--lossless")
        if out:
            args.extend(["--out", out])
        return self._client.run_verb("zoom", args)

    def ui(
        self,
        *,
        window: str | None = None,
        name: str | None = None,
        include_all: bool = False,
        offset: int | None = None,
    ) -> DesktopResult:
        """Inspect a window's AT-SPI accessibility tree."""
        args = ["ui"]
        if window:
            args.extend(["--window", window])
        if name:
            args.extend(["--name", name])
        if include_all:
            args.append("--all")
        if offset is not None:
            args.extend(["--offset", str(offset)])
        return self._client.run_verb("ui", args)

    def marks(
        self,
        *,
        window: str | None = None,
        name: str | None = None,
        out: str | None = None,
    ) -> DesktopResult:
        """Capture a window with numbered accessible controls (JPEG output)."""
        args = ["marks"]
        if window:
            args.extend(["--window", window])
        if name:
            args.extend(["--name", name])
        if out:
            args.extend(["--out", out])
        return self._client.run_verb("marks", args)

    def binds(self) -> DesktopResult:
        """List decoded compositor keybinds."""
        return self._client.run_verb("binds", ["binds"])

    def wait_for(
        self,
        event: WaitEvent,
        *,
        match: str | None = None,
        timeout: int = 10,
        window: str | None = None,
        gone: bool = False,
    ) -> DesktopResult:
        """Block on a Hyprland compositor or UI accessibility event."""
        bounded_timeout = max(1, min(60, int(timeout)))
        args = ["wait_for", event, "--timeout", str(bounded_timeout)]
        if match:
            args.extend(["--match", match])
        if window:
            args.extend(["--window", window])
        if gone:
            args.append("--gone")
        return self._client.run_verb(
            "wait_for",
            args,
            timeout=float(bounded_timeout + 5),
        )
