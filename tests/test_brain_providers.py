"""Unit tests for src/brain provider interface, context, adapters, and router."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import (  # noqa: E402
    AnthropicProvider,
    ConversationContext,
    LocalHttpProvider,
    Message,
    MockProvider,
    ModelProvider,
    ModelResponse,
    OpenAICompatibleProvider,
    ProviderError,
    ProviderRouter,
    Role,
    ToolCall,
    ToolSpec,
    redact_secrets,
)


class TestProviderProtocolAndContext(unittest.TestCase):
    def test_adapters_satisfy_protocol(self) -> None:
        self.assertIsInstance(MockProvider(), ModelProvider)
        self.assertIsInstance(
            OpenAICompatibleProvider(base_url="http://x", model="m"), ModelProvider
        )
        self.assertIsInstance(AnthropicProvider(model="m"), ModelProvider)
        self.assertIsInstance(LocalHttpProvider(model="m"), ModelProvider)
        self.assertIsInstance(ProviderRouter(MockProvider()), ModelProvider)

    def test_conversation_context_preserves_system_and_trims(self) -> None:
        ctx = ConversationContext(system_prompt="SYS", max_messages=4)
        for i in range(6):
            ctx.add_user(f"u{i}")
            ctx.add_assistant(f"a{i}")
        msgs = ctx.messages()
        self.assertEqual(msgs[0].role, Role.SYSTEM)
        self.assertEqual(msgs[0].content, "SYS")
        self.assertLessEqual(len(ctx), 4)
        ctx.clear()
        self.assertEqual(len(ctx), 0)
        self.assertEqual(ctx.messages()[0].content, "SYS")

    def test_trim_does_not_start_history_with_orphan_tool_message(self) -> None:
        ctx = ConversationContext(max_messages=4)
        ctx.add_user("u1")
        ctx.add_assistant(tool_calls=(ToolCall(id="c1", name="t"),))
        ctx.add_tool_result("c1", "t", "{}")
        ctx.add_user("u2")
        ctx.add_assistant("a2")
        # After trimming, first non-system message must not be an orphan TOOL message.
        non_sys = ctx.messages()[1:]
        self.assertNotEqual(non_sys[0].role, Role.TOOL)

    def test_secret_redaction(self) -> None:
        text = "Authorization: Bearer sk-1234567890abcdef token=mysecretval ghp_1234567890abcdef"
        cleaned = redact_secrets(text, extra_secrets=("custom-key-xyz",))
        self.assertNotIn("sk-1234567890abcdef", cleaned)
        self.assertNotIn("mysecretval", cleaned)
        self.assertNotIn("ghp_1234567890abcdef", cleaned)
        self.assertIn("[REDACTED]", cleaned)
        self.assertEqual(redact_secrets("val custom-key-xyz", ("custom-key-xyz",)), "val [REDACTED]")


class TestMockAndCloudAdapters(unittest.TestCase):
    def test_mock_provider_scripted_and_greeting(self) -> None:
        mock = MockProvider([ModelResponse(content="hi", provider="mock", model="m")])
        self.assertEqual(mock.generate([Message(Role.USER, "x")]).content, "hi")

        demo = MockProvider()
        res = demo.generate([Message(Role.USER, "Hello JARVIS.")])
        self.assertIn("Good day", res.content)

    def test_openai_compat_requires_api_key_when_configured(self) -> None:
        provider = OpenAICompatibleProvider(
            base_url="https://example.invalid/v1",
            model="test-model",
            api_key="",
        )
        with self.assertRaises(ProviderError) as ctx:
            provider.generate([Message(Role.USER, "hi")])
        self.assertTrue(ctx.exception.unavailable)

    def test_openai_compat_parses_tool_calls(self) -> None:
        fake_response = {
            "model": "gpt-test",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "desktop_observe",
                                    "arguments": json.dumps({}),
                                },
                            }
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }
        provider = OpenAICompatibleProvider(
            base_url="https://example.invalid/v1",
            model="gpt-test",
            api_key="sk-test-secret-0000",
        )
        with patch("src.brain.openai_compat.post_json", return_value=fake_response) as mock_post:
            res = provider.generate(
                [Message(Role.USER, "windows?")],
                tools=[ToolSpec(name="desktop_observe", description="desc")],
            )
            self.assertEqual(res.content, "")
            self.assertEqual(len(res.tool_calls), 1)
            self.assertEqual(res.tool_calls[0].name, "desktop_observe")
            self.assertEqual(res.usage["total_tokens"], 15)
            self.assertEqual(mock_post.call_args.args[0], "https://example.invalid/v1/chat/completions")

    def test_anthropic_adapter_parses_tool_use(self) -> None:
        fake_response = {
            "model": "claude-test",
            "stop_reason": "tool_use",
            "content": [
                {"type": "text", "text": "Checking."},
                {"type": "tool_use", "id": "toolu_1", "name": "desktop_observe", "input": {}},
            ],
            "usage": {"input_tokens": 12, "output_tokens": 8},
        }
        provider = AnthropicProvider(model="claude-test", api_key="sk-ant-test-0000")
        with patch("src.brain.anthropic_provider.post_json", return_value=fake_response):
            res = provider.generate(
                [Message(Role.SYSTEM, "sys"), Message(Role.USER, "hi")],
                tools=[ToolSpec(name="desktop_observe", description="desc")],
            )
            self.assertEqual(res.content, "Checking.")
            self.assertEqual(len(res.tool_calls), 1)
            self.assertEqual(res.tool_calls[0].id, "toolu_1")
            self.assertEqual(res.usage["prompt_tokens"], 12)


class TestLocalProviderAndRouter(unittest.TestCase):
    def test_local_endpoint_unavailable_reports_cleanly(self) -> None:
        # Port 1 on loopback refuses connections immediately without network access.
        local = LocalHttpProvider(
            base_url="http://127.0.0.1:1",
            model="local-test",
            style="ollama",
            timeout=1.0,
        )
        with self.assertRaises(ProviderError) as ctx:
            local.generate([Message(Role.USER, "hello")])
        self.assertTrue(ctx.exception.unavailable)
        self.assertIn("unavailable", str(ctx.exception).lower())

    def test_local_ollama_parses_tool_call(self) -> None:
        fake = {
            "model": "qwen-test",
            "done_reason": "stop",
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "desktop_observe", "arguments": {}}}
                ],
            },
        }
        local = LocalHttpProvider(style="ollama", model="qwen-test")
        with patch("src.brain.local_provider.post_json", return_value=fake):
            res = local.generate([Message(Role.USER, "hi")])
            self.assertEqual(len(res.tool_calls), 1)
            self.assertEqual(res.tool_calls[0].name, "desktop_observe")

    def test_router_falls_back_on_unavailable_not_on_bad_request(self) -> None:
        primary_down = MockProvider([ProviderError("down", provider="cloud", unavailable=True)])
        fallback = MockProvider([ModelResponse(content="local ok", provider="local", model="lm")])
        router = ProviderRouter(primary_down, fallback)
        res = router.generate([Message(Role.USER, "hi")])
        self.assertEqual(res.content, "local ok")
        self.assertEqual(router.name, "local")

        primary_bad = MockProvider([ProviderError("bad request", provider="cloud", unavailable=False, retryable=False)])
        router2 = ProviderRouter(primary_bad, fallback)
        with self.assertRaises(ProviderError):
            router2.generate([Message(Role.USER, "hi")])


if __name__ == "__main__":
    unittest.main()
