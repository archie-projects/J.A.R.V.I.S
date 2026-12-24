"""Local Unix-domain socket IPC bridge connecting the J.A.R.V.I.S. HUD to the Python runtime."""

from __future__ import annotations

from .bridge import (
    AlreadyRunningError,
    HudBridgeService,
    HudInstanceLock,
    HudSocketServer,
    default_socket_path,
    probe_existing_server,
)
from .protocol import (
    CLIENT_MESSAGE_TYPES,
    MAX_MESSAGE_BYTES,
    ProtocolError,
    encode_message,
    parse_client_message,
)

__all__ = [
    "AlreadyRunningError",
    "CLIENT_MESSAGE_TYPES",
    "HudBridgeService",
    "HudInstanceLock",
    "HudSocketServer",
    "MAX_MESSAGE_BYTES",
    "ProtocolError",
    "default_socket_path",
    "encode_message",
    "parse_client_message",
    "probe_existing_server",
]
