"""Local HTTP inference adapter for Ollama and llama.cpp-compatible servers.

Does not install runtimes or download models. Reports cleanly with
`ProviderError(unavailable=True)` when the local server is not running.
"""

from __future__ import annotations

import json
from typing import Any, Literal, Sequence

from .http_utils import RetryConfig, post_json
from .models import Message, ModelResponse, Role, ToolCall, ToolSpec
from .openai_compat import OpenAICompatibleProvider

LocalStyle = Literal["ollama", "openai"]


class LocalHttpProvider:
    """Adapter for local Ollama (`/api/chat`) or llama.cpp OpenAI-compat servers."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "local-model",
        style: LocalStyle = "ollama",
        timeout: float = 60.0,
        name: str | None = None,
        retry: RetryConfig | None = None,
    ) -> None:
        self.style: LocalStyle = style
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.name = name or (f"local_{style}")
        self.retry = retry
        self._openai_delegate = OpenAICompatibleProvider(
            base_url=self.base_url if self.base_url.endswith("/v1") else f"{self.base_url}/v1",
            model=self.model,
            api_key="",
            name=self.name,
            timeout=self.timeout,
            require_api_key=False,
            retry=retry,
        )

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        if self.style == "openai":
            return self._openai_delegate.generate(messages, tools)
        return self._generate_ollama(messages, tools)

    def _generate_ollama(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None,
    ) -> ModelResponse:
        ollama_msgs: list[dict[str, Any]] = []
        for msg in messages:
            entry: dict[str, Any] = {"role": msg.role.value, "content": msg.content}
            if msg.role == Role.ASSISTANT and msg.tool_calls:
                entry["tool_calls"] = [
                    {
                        "function": {
                            "name": tc.name,
                            "arguments": tc.arguments,
                        }
                    }
                    for tc in msg.tool_calls
                ]
            ollama_msgs.append(entry)

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": ollama_msgs,
            "stream": False,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]

        endpoint = (
            self.base_url
            if self.base_url.endswith("/api/chat")
            else f"{self.base_url}/api/chat"
        )
        raw = post_json(
            endpoint,
            payload,
            timeout=self.timeout,
            provider=self.name,
            retry=self.retry,
        )
        msg_obj = raw.get("message") or {}
        content = str(msg_obj.get("content") or "")
        calls: list[ToolCall] = []
        for idx, tc in enumerate(msg_obj.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    args = json.loads(raw_args)
                except json.JSONDecodeError:
                    args = {}
            elif isinstance(raw_args, dict):
                args = raw_args
            else:
                args = {}
            calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"ollama_call_{idx + 1}"),
                    name=str(fn.get("name") or ""),
                    arguments=args,
                )
            )
        return ModelResponse(
            content=content,
            tool_calls=tuple(calls),
            provider=self.name,
            model=str(raw.get("model") or self.model),
            finish_reason=str(raw.get("done_reason") or "stop"),
            raw=raw,
        )
