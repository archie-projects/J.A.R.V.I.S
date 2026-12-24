"""Registers Phase G1 Application Registry tools into ToolRegistry.

Exposes `list_apps`, `find_app` (read-only observation) and `open_app`
(policy-gated through existing DesktopActions + verified via DesktopObserver).
"""

from __future__ import annotations

from typing import Any

from src.apps import AppRegistry, open_app
from src.brain.models import ToolSpec
from src.desktop import DesktopActions, DesktopObserver

from .tools import ToolExecutionResult, ToolRegistry


def register_app_tools(
    registry: ToolRegistry,
    *,
    observer: DesktopObserver,
    actions: DesktopActions,
    app_registry: AppRegistry | None = None,
) -> AppRegistry:
    """Attach `list_apps`, `find_app`, and `open_app` to `registry`."""
    apps = app_registry or AppRegistry()

    def _list_apps(args: dict[str, Any]) -> ToolExecutionResult:
        query = str(args.get("query") or "")
        include_hidden = bool(args.get("include_hidden", False))
        only_available = bool(args.get("only_available", True))
        limit = int(args.get("limit", 30))
        entries = apps.list_apps(
            query=query,
            include_hidden=include_hidden,
            only_available=only_available,
            limit=limit,
        )
        return ToolExecutionResult(
            ok=True,
            tool="list_apps",
            data={
                "count": len(entries),
                "apps": [
                    {
                        "name": e.name,
                        "desktop_id": e.desktop_id,
                        "executable": e.executable,
                        "available": e.available,
                        "accepts_urls": e.accepts_urls,
                        "categories": list(e.categories),
                    }
                    for e in entries
                ],
            },
        )

    def _find_app(args: dict[str, Any]) -> ToolExecutionResult:
        query = str(args.get("name") or "").strip()
        if not query:
            return ToolExecutionResult(
                ok=False,
                tool="find_app",
                error="Argument 'name' must not be empty.",
            )
        entry = apps.find_app(query)
        if entry is None:
            return ToolExecutionResult(
                ok=False,
                tool="find_app",
                data={"query": query, "suggestions": apps.suggest(query)},
                error=f"No installed desktop entry matched '{query}'.",
            )
        return ToolExecutionResult(
            ok=entry.available,
            tool="find_app",
            data=entry.to_dict(),
            error=None if entry.available else f"Desktop entry '{entry.name}' found, but executable '{entry.executable}' is unavailable.",
        )

    def _open_app(args: dict[str, Any]) -> ToolExecutionResult:
        outcome = open_app(
            str(args.get("name") or ""),
            workspace=args.get("workspace"),
            url=args.get("url"),
            wait=int(args.get("wait", 10)),
            background=args.get("background"),
            registry=apps,
            observer=observer,
            actions=actions,
        )
        return ToolExecutionResult(
            ok=outcome.ok,
            tool="open_app",
            data=outcome.to_dict(),
            error=outcome.error,
            refused=outcome.refused,
            approval_required=outcome.approval_required,
            declined=outcome.declined,
        )

    registry.register(
        ToolSpec(
            name="list_apps",
            description="List installed Linux desktop applications discovered from .desktop entries.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional name/alias filter."},
                    "include_hidden": {"type": "boolean"},
                    "only_available": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
            },
            category="observe",
        ),
        _list_apps,
        is_action=False,
    )
    registry.register(
        ToolSpec(
            name="find_app",
            description=(
                "Resolve a spoken application name or alias (e.g. 'helium', 'code', 'spotify') "
                "to its installed .desktop entry and verify executable availability."
            ),
            parameters={
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "description": "Application name or spoken alias."},
                },
            },
            category="observe",
        ),
        _find_app,
        is_action=False,
    )
    registry.register(
        ToolSpec(
            name="open_app",
            description=(
                "Launch an installed desktop application by name/alias using its verified .desktop entry "
                "(with optional workspace and http/https URL), then verify via DesktopObserver that its "
                "window actually appeared. Always prefer this over guessing binary names with desktop_launch."
            ),
            parameters={
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "description": "Application name or alias (e.g. 'helium')."},
                    "workspace": {"type": "string", "description": "Optional target Hyprland workspace."},
                    "url": {"type": "string", "description": "Optional http:// or https:// URL for URL-capable apps."},
                    "wait": {"type": "integer", "description": "Seconds to wait for window (default 10)."},
                    "background": {"type": "boolean"},
                },
            },
            category="action",
        ),
        _open_app,
        is_action=True,
    )

    return apps
