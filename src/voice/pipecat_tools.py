"""Bridge between J.A.R.V.I.S. ToolRegistry/ToolDispatcher and Pipecat function calling.

Every tool call initiated by Pipecat's NvidiaLLMService is routed through the
central `ToolDispatcher`, preserving schema validation, timeouts,
PermissionPolicy approvals (including HUD cards), privilege-escalation denial,
and append-only SQLite AuditStore logging.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from src.brain.models import ToolCall
from src.runtime.dispatcher import ToolDispatcher
from src.runtime.tools import ToolRegistry

logger = logging.getLogger(__name__)


def build_pipecat_tools_schema(registry: ToolRegistry) -> tuple[Any, list[str]]:
    """Build a Pipecat `ToolsSchema` from the registered J.A.R.V.I.S. allow-list."""
    from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
    from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema

    specs = registry.specs()
    if not specs:
        return None, []

    standard_tools: list[FunctionSchema] = []
    names: list[str] = []
    for spec in specs:
        params = spec.parameters if isinstance(spec.parameters, dict) else {}
        properties = params.get("properties") if isinstance(params.get("properties"), dict) else {}
        required = list(params.get("required") or [])
        standard_tools.append(
            FunctionSchema(
                name=spec.name,
                description=spec.description or f"Execute {spec.name}",
                properties=properties,
                required=required,
            )
        )
        names.append(spec.name)

    return ToolsSchema(standard_tools=standard_tools), names


def make_dispatcher_handler(
    tool_name: str,
    dispatcher: ToolDispatcher,
    *,
    on_tool_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> Callable[[Any], Any]:
    """Create an async Pipecat tool callback backed strictly by `ToolDispatcher`."""

    async def _handler(params: Any) -> None:
        raw_args = getattr(params, "arguments", None)
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        call_id = str(getattr(params, "tool_call_id", "") or "")

        if on_tool_event is not None:
            on_tool_event("tool_start", {"tool": tool_name, "args": args})

        result = await asyncio.to_thread(
            dispatcher.dispatch,
            ToolCall(id=call_id or tool_name, name=tool_name, arguments=args),
        )

        if on_tool_event is not None:
            on_tool_event(
                "tool_result",
                {
                    "tool": tool_name,
                    "ok": result.ok,
                    "declined": result.declined,
                    "refused": result.refused,
                    "duration_ms": round(result.duration_ms, 1),
                },
            )

        payload = result.to_dict()
        result_cb = getattr(params, "result_callback", None)
        if result_cb is not None:
            await result_cb(payload)

    return _handler


def register_jarvis_tools_with_llm(
    llm: Any,
    registry: ToolRegistry,
    dispatcher: ToolDispatcher,
    *,
    on_tool_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> tuple[Any, list[str]]:
    """Convert `registry` into a `ToolsSchema` and register all handlers on `llm`."""
    schema, names = build_pipecat_tools_schema(registry)
    if schema is None:
        return None, []
    for name in names:
        llm.register_function(
            name,
            make_dispatcher_handler(name, dispatcher, on_tool_event=on_tool_event),
        )
    logger.info("Registered %d J.A.R.V.I.S. tools with Pipecat LLM", len(names))
    return schema, names
