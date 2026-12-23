"""Interactive terminal chat interface for the standalone J.A.R.V.I.S. runtime."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Callable, Sequence

from src.brain import ConversationContext, ModelProvider, list_provider_presets, redact_secrets
from src.desktop import HypruseClient, PermissionPolicy
from src.runtime import (
    JarvisOrchestrator,
    RuntimeConfig,
    ToolDispatcher,
    ToolRegistry,
    always_deny_approval_handler,
    build_provider,
    make_terminal_approval_handler,
    register_desktop_tools,
)


class _RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str, secrets: tuple[str, ...] = ()) -> None:
        super().__init__(fmt)
        self._secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record), self._secrets)


def _configure_logging(debug: bool, secrets: tuple[str, ...] = ()) -> None:
    level = logging.DEBUG if debug else logging.WARNING
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        _RedactingFormatter("[%(levelname)s] %(name)s: %(message)s", secrets=secrets)
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def build_orchestrator(
    config: RuntimeConfig,
    *,
    provider: ModelProvider | None = None,
    register_desktop: bool = True,
    interactive_approval: bool = True,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> JarvisOrchestrator:
    """Wire together provider, context, registry, policy, and orchestrator."""
    secrets = (config.cloud_api_key,) if config.cloud_api_key else ()
    active_provider = provider or build_provider(config)
    registry = ToolRegistry()

    if register_desktop:
        approval_handler = (
            make_terminal_approval_handler(
                input_fn=input_fn,
                output_fn=output_fn,
                secrets=secrets,
            )
            if interactive_approval
            else always_deny_approval_handler()
        )
        policy = PermissionPolicy(approval_handler=approval_handler)
        client = HypruseClient(binary=config.hypruse_bin)
        register_desktop_tools(registry, client=client, policy=policy)

    context = ConversationContext(max_messages=config.max_history_messages)
    dispatcher = ToolDispatcher(
        registry,
        timeout_seconds=config.tool_timeout_seconds,
        secrets=secrets,
    )
    return JarvisOrchestrator(
        active_provider,
        registry,
        context=context,
        dispatcher=dispatcher,
        max_tool_steps=config.max_tool_steps,
        tool_timeout_seconds=config.tool_timeout_seconds,
    )


def _help_text() -> str:
    return (
        "Commands:\n"
        "  /help     Show this help message\n"
        "  /tools    List registered observe and action tools\n"
        "  /config   Show active configuration (secrets redacted)\n"
        "  /clear    Clear conversation history\n"
        "  /exit     Quit J.A.R.V.I.S. (also /quit, exit, quit)"
    )


def run_repl(
    orchestrator: JarvisOrchestrator,
    config: RuntimeConfig,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    """Run the interactive terminal conversation loop."""
    output_fn(
        f"J.A.R.V.I.S. online (provider={orchestrator.provider.name}, "
        f"model={orchestrator.provider.model}, tools={len(orchestrator.registry)}). "
        "Type /help for commands or /exit to quit."
    )

    while True:
        try:
            user_input = input_fn("\nYou> ")
        except (EOFError, KeyboardInterrupt):
            output_fn("\nJ.A.R.V.I.S.> Goodbye.")
            return 0

        text = user_input.strip()
        if not text:
            continue

        cmd = text.lower()
        if cmd in ("/exit", "/quit", "exit", "quit"):
            output_fn("J.A.R.V.I.S.> Goodbye.")
            return 0
        if cmd == "/help":
            output_fn(_help_text())
            continue
        if cmd == "/clear":
            orchestrator.context.clear()
            output_fn("Session history cleared.")
            continue
        if cmd == "/config":
            output_fn(json.dumps(config.safe_dict(), indent=2))
            continue
        if cmd == "/tools":
            obs = orchestrator.registry.observe_names()
            act = orchestrator.registry.action_names()
            output_fn(f"Observe tools ({len(obs)}): {', '.join(obs) or 'none'}")
            output_fn(f"Action tools  ({len(act)}): {', '.join(act) or 'none'}")
            continue

        result = orchestrator.handle_user_message(text)
        output_fn(f"\nJ.A.R.V.I.S.> {result.reply}")
        if config.debug:
            output_fn(
                f"[debug] provider={result.provider} model={result.model} "
                f"steps={result.steps_used} tools={len(result.tool_trace)} "
                f"status={result.stopped_reason}"
            )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="Standalone J.A.R.V.I.S. voice-and-text desktop assistant runtime (Phase D CLI).",
    )
    parser.add_argument(
        "--provider",
        choices=(
            "mock",
            "nvidia",
            "nemotron",
            "openrouter",
            "openai",
            "openai_compat",
            "gemini_compat",
            "gemini",
            "anthropic",
            "claude",
            "ollama",
            "llamacpp",
        ),
        default=None,
        help="Override JARVIS_PROVIDER for this run.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Override JARVIS_CLOUD_MODEL for this run.",
    )
    parser.add_argument(
        "--list-providers",
        action="store_true",
        help="List built-in cloud provider presets (no secrets) and exit.",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to optional .env file (defaults to project-root .env if present).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        default=None,
        help="Enable debug logging (secrets remain redacted).",
    )
    parser.add_argument(
        "--no-desktop-tools",
        action="store_true",
        help="Start without registering Hypruse desktop tools.",
    )
    parser.add_argument(
        "--non-interactive-deny",
        action="store_true",
        help="Automatically decline any action that requires approval.",
    )
    parser.add_argument(
        "--show-config",
        action="store_true",
        help="Print redacted configuration and exit.",
    )
    parser.add_argument(
        "--once",
        default=None,
        help="Process a single user message, print the reply, and exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.list_providers:
        print(json.dumps(list_provider_presets(), indent=2))
        return 0

    env_file = Path(args.env_file) if args.env_file else None
    config = RuntimeConfig.from_env(
        env_file=env_file if env_file is not None else Path(__file__).resolve().parents[2] / ".env",
        provider_override=args.provider,
        model_override=args.model,
        debug_override=args.debug,
    )
    secrets = (config.cloud_api_key,) if config.cloud_api_key else ()
    _configure_logging(config.debug, secrets=secrets)

    if args.show_config:
        print(json.dumps(config.safe_dict(), indent=2))
        return 0

    try:
        orchestrator = build_orchestrator(
            config,
            register_desktop=not args.no_desktop_tools,
            interactive_approval=not args.non_interactive_deny,
        )
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.once is not None:
        result = orchestrator.handle_user_message(args.once)
        print(result.reply)
        return 0 if result.stopped_reason != "provider_error" else 1

    return run_repl(orchestrator, config)


if __name__ == "__main__":
    raise SystemExit(main())
