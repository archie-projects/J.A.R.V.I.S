"""Native Hypruse MCP stdio integration descriptor and handshake probe.

Hypruse 0.17.0 ships a built-in MCP server (`bin/hypruse serve`). Any
MCP-compatible J.A.R.V.I.S orchestrator can connect directly to it over stdio
instead of reimplementing desktop IPC.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .hypruse_client import DEFAULT_HYPRUSE_BIN

DEFAULT_MCP_TOOLS: tuple[str, ...] = (
    "desktop",
    "screenshot",
    "zoom",
    "ui",
    "marks",
    "binds",
    "wait_for",
    "pointer",
    "keyboard",
    "click_ui",
    "hypr",
    "launch",
    "use_bind",
    "sequence",
)


def mcp_server_config(
    binary: str | Path = DEFAULT_HYPRUSE_BIN,
    *,
    enable_clipboard: bool = False,
    readonly: bool = False,
    screenshot_mode: str = "image",
) -> dict[str, Any]:
    """Return a standard MCP client server entry for Hypruse stdio."""
    env: dict[str, str] = {"HYPRUSE_SCREENSHOT_MODE": screenshot_mode}
    if enable_clipboard:
        env["HYPRUSE_CLIPBOARD"] = "1"
    if readonly:
        env["HYPRUSE_READONLY"] = "1"
    return {
        "command": str(binary),
        "args": ["serve"],
        "env": env,
    }


def probe_mcp_tools(
    binary: str | Path = DEFAULT_HYPRUSE_BIN,
    *,
    timeout: float = 10.0,
) -> list[str]:
    """Perform a read-only MCP initialize + tools/list handshake over stdio."""
    init_req = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "jarvis-desktop-probe", "version": "0.1.0"},
        },
    }) + "\n"
    list_req = (
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n"
    )
    proc = subprocess.run(
        [str(binary), "serve"],
        input=init_req + list_req,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("id") == 2 and "result" in obj:
            return [tool["name"] for tool in obj["result"].get("tools", [])]
    return []
