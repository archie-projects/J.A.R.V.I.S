"""Deterministic mock provider for offline CLI testing and unit tests."""

from __future__ import annotations

import json
import re
from collections import deque
from typing import Any, Callable, Sequence

from .models import Message, ModelResponse, Role, ToolCall, ToolSpec

_OPEN_APP_RE = re.compile(r"^\s*(?:open|launch|start)\s+([A-Za-z0-9_.+-]+)\s*$", re.IGNORECASE)
_CLOSE_WIN_RE = re.compile(r"^\s*close\s+window\s+(0x[0-9a-fA-F]+)\s*$", re.IGNORECASE)


class MockProvider:
    """Offline provider supporting scripted queues or simple conversational demos.

    If `responses` is provided, each `generate()` pops the next scripted
    `ModelResponse` (or raises an exception item). Otherwise, a deterministic
    intent responder demonstrates greetings and desktop tool calls cleanly.
    """

    def __init__(
        self,
        responses: Sequence[ModelResponse | Exception] | None = None,
        *,
        name: str = "mock",
        model: str = "mock-deterministic-v1",
        responder: Callable[[Sequence[Message], Sequence[ToolSpec] | None], ModelResponse] | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self._queue: deque[ModelResponse | Exception] | None = (
            deque(responses) if responses is not None else None
        )
        self._responder = responder
        self.calls: list[list[Message]] = []
        self._counter = 0

    def _next_id(self) -> str:
        self._counter += 1
        return f"mock_call_{self._counter}"

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        self.calls.append(list(messages))

        if self._queue is not None:
            if not self._queue:
                return ModelResponse(
                    content="[mock] No more scripted responses.",
                    provider=self.name,
                    model=self.model,
                )
            item = self._queue.popleft()
            if isinstance(item, Exception):
                raise item
            return item

        if self._responder is not None:
            return self._responder(messages, tools)

        return self._default_reply(messages, tools)

    def _default_reply(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None,
    ) -> ModelResponse:
        if not messages:
            return ModelResponse(
                content="Good day. How can I help?",
                provider=self.name,
                model=self.model,
            )

        last = messages[-1]
        available = {t.name for t in (tools or ())}

        # Summarize tool results right after a tool turn.
        if last.role == Role.TOOL:
            return ModelResponse(
                content=self._summarize_tool_result(last.name or "tool", last.content),
                provider=self.name,
                model=self.model,
            )

        text = last.content.strip()
        lower = text.lower()

        if re.search(r"\b(hello|hi|hey|good morning|good afternoon|good evening)\b", lower):
            return ModelResponse(
                content="Good day. How can I help?",
                provider=self.name,
                model=self.model,
            )

        if any(phrase in lower for phrase in ("open windows", "show windows", "list windows", "my windows", "observe desktop")):
            if "desktop_observe" in available:
                return ModelResponse(
                    tool_calls=(ToolCall(id=self._next_id(), name="desktop_observe", arguments={}),),
                    provider=self.name,
                    model=self.model,
                    finish_reason="tool_calls",
                )
            return ModelResponse(
                content="Desktop observation tool is not registered in this session.",
                provider=self.name,
                model=self.model,
            )

        if "screenshot" in lower and "desktop_screenshot" in available:
            return ModelResponse(
                tool_calls=(ToolCall(id=self._next_id(), name="desktop_screenshot", arguments={}),),
                provider=self.name,
                model=self.model,
                finish_reason="tool_calls",
            )

        if "binds" in lower and "desktop_binds" in available:
            return ModelResponse(
                tool_calls=(ToolCall(id=self._next_id(), name="desktop_binds", arguments={}),),
                provider=self.name,
                model=self.model,
                finish_reason="tool_calls",
            )

        if "test sudo" in lower and "desktop_launch" in available:
            return ModelResponse(
                tool_calls=(
                    ToolCall(
                        id=self._next_id(),
                        name="desktop_launch",
                        arguments={"command": ["sudo", "id"]},
                    ),
                ),
                provider=self.name,
                model=self.model,
                finish_reason="tool_calls",
            )

        close_match = _CLOSE_WIN_RE.match(text)
        if close_match and "desktop_window_manage" in available:
            addr = close_match.group(1)
            return ModelResponse(
                tool_calls=(
                    ToolCall(
                        id=self._next_id(),
                        name="desktop_window_manage",
                        arguments={"action": "close_window", "address": addr},
                    ),
                ),
                provider=self.name,
                model=self.model,
                finish_reason="tool_calls",
            )

        open_match = _OPEN_APP_RE.match(text)
        if open_match and "desktop_launch" in available:
            app = open_match.group(1).lower()
            return ModelResponse(
                tool_calls=(
                    ToolCall(
                        id=self._next_id(),
                        name="desktop_launch",
                        arguments={"command": [app]},
                    ),
                ),
                provider=self.name,
                model=self.model,
                finish_reason="tool_calls",
            )

        return ModelResponse(
            content=(
                f"[mock mode] I received: \"{text}\". "
                "Try 'Hello JARVIS', 'Show me my open windows', 'Open firefox', "
                "'Take a screenshot', or configure a real AI provider via .env."
            ),
            provider=self.name,
            model=self.model,
        )

    def _summarize_tool_result(self, tool_name: str, raw_content: str) -> str:
        try:
            payload: dict[str, Any] = json.loads(raw_content)
        except json.JSONDecodeError:
            return f"Tool '{tool_name}' returned: {raw_content}"

        if not payload.get("ok"):
            if payload.get("declined"):
                return f"Understood — you declined '{tool_name}': {payload.get('error', 'action cancelled')}."
            if payload.get("refused"):
                return f"Action '{tool_name}' was refused by policy: {payload.get('error', 'refused')}."
            return f"Tool '{tool_name}' failed: {payload.get('error', 'unknown error')}."

        data = payload.get("data")
        if tool_name == "desktop_observe" and isinstance(data, dict):
            windows = data.get("windows") or []
            if not windows:
                return "I checked the desktop, and there are no open windows."
            lines = [f"You have {len(windows)} open window(s):"]
            for win in windows:
                ws = win.get("workspace", "?")
                cls = win.get("class", "unknown")
                title = win.get("title", "")
                addr = win.get("address", "")
                lines.append(f"- [ws {ws}] {cls}: {title} ({addr})")
            return "\n".join(lines)

        return f"Tool '{tool_name}' succeeded: {data}"
