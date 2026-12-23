"""Standalone Unix-domain socket server hosting the J.A.R.V.I.S. HUD bridge."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path
from typing import Sequence

from src.audit import AuditStore
from src.brain import ConversationContext
from src.desktop import HypruseClient, PermissionPolicy
from src.memory import MemoryStore
from src.runtime import (
    JarvisOrchestrator,
    RuntimeConfig,
    ToolDispatcher,
    ToolRegistry,
    build_provider,
    load_dotenv,
    register_desktop_tools,
    register_memory_tools,
)
from src.ui import HudBridgeService, HudSocketServer, default_socket_path
from src.voice import VoiceConfig


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis-hud-server",
        description="Owner-only Unix socket IPC server connecting Quickshell HUD to J.A.R.V.I.S.",
    )
    parser.add_argument("--socket", default=None, help="Unix socket path (default: $XDG_RUNTIME_DIR/jarvis-hud.sock).")
    parser.add_argument("--provider", default=None, help="Override JARVIS_PROVIDER.")
    parser.add_argument("--model", default=None, help="Override JARVIS_CLOUD_MODEL.")
    parser.add_argument("--env-file", default=None, help="Optional .env path.")
    parser.add_argument("--no-desktop-tools", action="store_true", help="Disable Hypruse desktop tools.")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="[%(levelname)s] %(name)s: %(message)s",
    )

    env_path = Path(args.env_file) if args.env_file else Path(__file__).resolve().parents[2] / ".env"
    merged_env = dict(load_dotenv(env_path))
    import os

    merged_env.update(os.environ)

    runtime_cfg = RuntimeConfig.from_env(
        env=merged_env,
        env_file=None,
        provider_override=args.provider,
        model_override=args.model,
        debug_override=args.debug or None,
    )
    voice_cfg = VoiceConfig.from_env(merged_env)
    secrets = (runtime_cfg.cloud_api_key,) if runtime_cfg.cloud_api_key else ()

    memory_store = MemoryStore(runtime_cfg.memory_db_path, secrets=secrets) if runtime_cfg.memory_enabled else None
    audit_store = AuditStore(runtime_cfg.audit_db_path, secrets=secrets) if runtime_cfg.audit_enabled else None

    provider = build_provider(runtime_cfg)
    registry = ToolRegistry()
    if memory_store is not None:
        register_memory_tools(registry, memory_store, default_project=runtime_cfg.memory_project)

    context = ConversationContext(max_messages=runtime_cfg.max_history_messages)
    dispatcher = ToolDispatcher(
        registry,
        timeout_seconds=runtime_cfg.tool_timeout_seconds,
        secrets=secrets,
        audit_store=audit_store,
    )
    orchestrator = JarvisOrchestrator(
        provider,
        registry,
        context=context,
        dispatcher=dispatcher,
        memory_store=memory_store,
        memory_project=runtime_cfg.memory_project,
        memory_max_items=runtime_cfg.memory_max_context_items,
        memory_max_chars=runtime_cfg.memory_max_context_chars,
        max_tool_steps=runtime_cfg.max_tool_steps,
        tool_timeout_seconds=runtime_cfg.tool_timeout_seconds,
    )

    bridge = HudBridgeService(
        orchestrator,
        runtime_config=runtime_cfg,
        voice_config=voice_cfg,
        memory_store=memory_store,
        audit_store=audit_store,
    )

    if not args.no_desktop_tools:
        policy = PermissionPolicy(approval_handler=bridge.make_approval_handler())
        client = HypruseClient(binary=runtime_cfg.hypruse_bin)
        register_desktop_tools(registry, client=client, policy=policy)

    sock_path = Path(args.socket) if args.socket else default_socket_path()
    server = HudSocketServer(bridge, socket_path=sock_path)
    bound_path = server.start()
    print(f"J.A.R.V.I.S. HUD IPC server listening on {bound_path} (mode 0600)", flush=True)

    stop_event = threading.Event()

    def _on_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    try:
        while not stop_event.is_set():
            stop_event.wait(0.25)
    finally:
        server.stop()
        print("J.A.R.V.I.S. HUD IPC server stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
