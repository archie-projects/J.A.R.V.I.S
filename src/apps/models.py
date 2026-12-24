"""Data models for J.A.R.V.I.S. Phase G1 Application Registry."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AppEntry:
    """Parsed and validated installed desktop application entry."""

    desktop_id: str
    name: str
    exec_raw: str
    argv: tuple[str, ...]
    executable: str
    executable_path: str
    available: bool
    desktop_path: str
    source_dir: str
    generic_name: str = ""
    comment: str = ""
    categories: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    startup_wm_class: str = ""
    terminal: bool = False
    no_display: bool = False
    accepts_urls: bool = False
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "desktop_id": self.desktop_id,
            "name": self.name,
            "executable": self.executable,
            "executable_path": self.executable_path,
            "available": self.available,
            "command_template": list(self.argv),
            "generic_name": self.generic_name,
            "comment": self.comment,
            "categories": list(self.categories),
            "startup_wm_class": self.startup_wm_class,
            "terminal": self.terminal,
            "no_display": self.no_display,
            "accepts_urls": self.accepts_urls,
            "aliases": list(self.aliases),
            "desktop_path": self.desktop_path,
        }


@dataclass(frozen=True)
class OpenAppOutcome:
    """Structured, grounded outcome of attempting to launch & verify an app."""

    ok: bool
    query: str
    app_name: str = ""
    desktop_id: str = ""
    command: tuple[str, ...] = ()
    workspace: str | None = None
    url: str | None = None
    launched: bool = False
    window_verified: bool = False
    workspace_verified: bool | None = None
    partial: bool = False
    window: dict[str, Any] | None = None
    error: str | None = None
    refused: bool = False
    approval_required: bool = False
    declined: bool = False
    suggestions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "query": self.query,
            "app_name": self.app_name,
            "desktop_id": self.desktop_id,
            "command": list(self.command),
            "workspace": self.workspace,
            "url": self.url,
            "launched": self.launched,
            "window_verified": self.window_verified,
            "workspace_verified": self.workspace_verified,
            "partial": self.partial,
            "window": self.window,
            "error": self.error,
            "refused": self.refused,
            "approval_required": self.approval_required,
            "declined": self.declined,
            "suggestions": list(self.suggestions),
        }
