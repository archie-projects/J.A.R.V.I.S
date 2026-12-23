"""J.A.R.V.I.S desktop-control package backed by Hypruse 0.17.0."""

from .actions import DesktopActions
from .hypruse_client import DEFAULT_HYPRUSE_BIN, HypruseClient, HypruseError
from .mcp_config import DEFAULT_MCP_TOOLS, mcp_server_config, probe_mcp_tools
from .models import (
    ActionCategory,
    DesktopResult,
    HypruseExitCode,
    PermissionRequest,
    PolicyDecision,
    PolicyOutcome,
)
from .observer import DesktopObserver
from .policy import ApprovalHandler, PermissionPolicy

__all__ = [
    "ActionCategory",
    "ApprovalHandler",
    "DEFAULT_HYPRUSE_BIN",
    "DEFAULT_MCP_TOOLS",
    "DesktopActions",
    "DesktopObserver",
    "DesktopResult",
    "HypruseClient",
    "HypruseError",
    "HypruseExitCode",
    "PermissionPolicy",
    "PermissionRequest",
    "PolicyDecision",
    "PolicyOutcome",
    "mcp_server_config",
    "probe_mcp_tools",
]
