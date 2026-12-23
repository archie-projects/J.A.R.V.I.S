"""Comprehensive mocked-network tests for Phase F1 cloud providers and retries."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import (  # noqa: E402
    AnthropicProvider,
    LocalHttpProvider,
    Message,
    OpenAICompatibleProvider,
    ProviderError,
    ProviderRouter,
    RetryConfig,
    Role,
    get_provider_preset,
    list_provider_presets,
    redact_secrets,
    resolve_provider_name,
)
from src.brain.http_utils import post_json  # noqa: E402
from src.runtime import RuntimeConfig, build_provider  # noqa: E402
from src.voice import ElevenLabsTtsAdapter, PiperTtsAdapter  # noqa: E402


def _http_error(code: int, body: str, *, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return urllib.error.HTTPError(
        url="https://example.invalid/v1/chat/completions",
        code=code,
        msg=f"HTTP {code}",
        hdrs=headers,  # type: ignore[arg-type]
        fp=io.BytesIO(body.encode("utf-8")),
    )


def _ok_response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class TestPresetsAndSelection(unittest.TestCase):
    def test_nvidia_and_openrouter_presets(self) -> None:
        self.assertEqual(resolve_provider_name("nemotron"), "nvidia")
        self.assertEqual(resolve_provider_name("claude"), "anthropic")
        self.assertEqual(resolve_provider_name("gemini"), "gemini_compat")

        nv = get_provider_preset("nemotron")
        assert nv is not None
        self.assertEqual(nv.base_url, "https://integrate.api.nvidia.com/v1")
        self.assertEqual(nv.api_key_env, "NVIDIA_API_KEY")
        self.assertIn("nemotron", nv.default_model)

        or_preset = get_provider_preset("openrouter")
        assert or_preset is not None
        self.assertEqual(or_preset.base_url, "https://openrouter.ai/api/v1")
        self.assertEqual(or_preset.api_key_env, "OPENROUTER_API_KEY")
        self.assertTrue(or_preset.default_model.endswith(":free"))

        summary = list_provider_presets()
        self.assertIn("nvidia", summary)
        self.assertIn("openrouter", summary)
        self.assertNotIn("nvapi-", json.dumps(summary))

    def test_config_resolves_preset_keys_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text(
                "JARVIS_PROVIDER=nemotron\n"
                "NVIDIA_API_KEY=nvapi-super-secret-value-123456\n"
                "JARVIS_LOCAL_ENABLED=true\n"
                "JARVIS_LOCAL_MODEL=qwen3.5:9b\n"
                "JARVIS_MAX_RETRIES=4\n"
                "JARVIS_RETRY_BASE_DELAY=0.2\n"
                "JARVIS_RETRY_MAX_DELAY=5.0\n",
                encoding="utf-8",
            )
            cfg = RuntimeConfig.from_env(env={}, env_file=env_path)
            self.assertEqual(cfg.provider, "nvidia")
            self.assertEqual(cfg.cloud_base_url, "https://integrate.api.nvidia.com/v1")
            self.assertEqual(cfg.cloud_api_key_env, "NVIDIA_API_KEY")
            self.assertEqual(cfg.max_retries, 4)
            self.assertAlmostEqual(cfg.retry_base_delay, 0.2)
            self.assertAlmostEqual(cfg.retry_max_delay, 5.0)
            safe = cfg.safe_dict()
            self.assertEqual(safe["cloud_api_key"], "<set>")
            self.assertNotIn("nvapi-super-secret-value-123456", json.dumps(safe))

            provider = build_provider(cfg)
            self.assertIsInstance(provider, ProviderRouter)
            assert isinstance(provider, ProviderRouter)
            self.assertIsInstance(provider.primary, OpenAICompatibleProvider)
            self.assertIsInstance(provider.fallback, LocalHttpProvider)
            self.assertEqual(provider.primary.name, "nvidia")
            self.assertEqual(provider.primary.retry.max_retries, 4)

    def test_model_override_and_openrouter_headers(self) -> None:
        cfg = RuntimeConfig.from_env(
            env={
                "JARVIS_PROVIDER": "openrouter",
                "OPENROUTER_API_KEY": "sk-or-secret-token-123456",
            },
            env_file=None,
            model_override="openrouter/free",
        )
        self.assertEqual(cfg.cloud_model, "openrouter/free")
        provider = build_provider(cfg)
        self.assertIsInstance(provider, OpenAICompatibleProvider)
        assert isinstance(provider, OpenAICompatibleProvider)
        self.assertEqual(provider._extra_headers.get("X-Title"), "J.A.R.V.I.S.")


class TestRetriesBackoffAndFallback(unittest.TestCase):
    def test_retries_on_429_and_503_with_exponential_backoff(self) -> None:
        sleeps: list[float] = []
        ok = _ok_response({"choices": [{"message": {"content": "ok"}}]})
        retry_cfg = RetryConfig(max_retries=3, base_delay=0.5, max_delay=10.0, backoff_factor=2.0, jitter=0.0)

        with patch(
            "src.brain.http_utils.urllib.request.urlopen",
            side_effect=[
                _http_error(429, "rate limited"),
                _http_error(503, "busy"),
                ok,
            ],
        ) as mock_open:
            data = post_json(
                "https://example.invalid/v1/chat/completions",
                {"model": "m", "messages": []},
                provider="nvidia",
                retry=retry_cfg,
                sleep_fn=sleeps.append,
            )
        self.assertEqual(mock_open.call_count, 3)
        self.assertEqual(sleeps, [0.5, 1.0])
        self.assertEqual(data["choices"][0]["message"]["content"], "ok")

    def test_respects_retry_after_header_capped_at_max_delay(self) -> None:
        sleeps: list[float] = []
        retry_cfg = RetryConfig(max_retries=2, base_delay=0.5, max_delay=3.0, jitter=0.0)
        with patch(
            "src.brain.http_utils.urllib.request.urlopen",
            side_effect=[
                _http_error(429, "slow down", retry_after="99"),
                _ok_response({"ok": True}),
            ],
        ):
            res = post_json(
                "https://example.invalid/v1/chat/completions",
                {},
                retry=retry_cfg,
                sleep_fn=sleeps.append,
            )
        self.assertTrue(res["ok"])
        self.assertEqual(sleeps, [3.0])

    def test_non_retryable_401_fails_immediately_and_redacts_key(self) -> None:
        sleeps: list[float] = []
        retry_cfg = RetryConfig(max_retries=3, base_delay=0.5, jitter=0.0)
        secret = "nvapi-abc1234567890SECRET"
        with patch(
            "src.brain.http_utils.urllib.request.urlopen",
            side_effect=[_http_error(401, f"invalid key {secret}")],
        ) as mock_open:
            with self.assertRaises(ProviderError) as ctx:
                post_json(
                    "https://integrate.api.nvidia.com/v1/chat/completions",
                    {},
                    provider="nvidia",
                    secrets=(secret,),
                    retry=retry_cfg,
                    sleep_fn=sleeps.append,
                )
        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(sleeps, [])
        self.assertFalse(ctx.exception.retryable)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

    def test_network_timeout_retries_then_triggers_local_fallback(self) -> None:
        sleeps: list[float] = []
        retry_cfg = RetryConfig(max_retries=2, base_delay=0.1, max_delay=1.0, jitter=0.0)
        primary = OpenAICompatibleProvider(
            base_url="https://integrate.api.nvidia.com/v1",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            api_key="nvapi-test-key-000000",
            name="nvidia",
            timeout=2.0,
            retry=retry_cfg,
        )
        local = LocalHttpProvider(
            base_url="http://127.0.0.1:11434",
            model="qwen3.5:9b",
            style="ollama",
        )
        router = ProviderRouter(primary, local)

        local_reply = {
            "model": "qwen3.5:9b",
            "message": {"role": "assistant", "content": "local fallback reply"},
        }
        with patch(
            "src.brain.http_utils.urllib.request.urlopen",
            side_effect=[
                TimeoutError("timed out"),
                TimeoutError("timed out"),
                TimeoutError("timed out"),
                _ok_response(local_reply),
            ],
        ) as mock_open, patch("src.brain.http_utils.time.sleep", side_effect=sleeps.append):
            res = router.generate([Message(Role.USER, "hello")])

        self.assertEqual(mock_open.call_count, 4)  # 3 cloud attempts + 1 local attempt
        self.assertEqual(sleeps, [0.1, 0.2])
        self.assertEqual(res.content, "local fallback reply")
        self.assertEqual(router.name, "local_ollama")

    def test_redact_patterns_cover_nvidia_openrouter_and_xi_key(self) -> None:
        raw = "nvapi-1234567890abcdef sk-or-v1-abcdef123456 xi-api-key: secretvalue123"
        cleaned = redact_secrets(raw)
        self.assertNotIn("nvapi-1234567890abcdef", cleaned)
        self.assertNotIn("sk-or-v1-abcdef123456", cleaned)
        self.assertNotIn("secretvalue123", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_anthropic_passes_retry_config(self) -> None:
        retry_cfg = RetryConfig(max_retries=2, base_delay=0.1, jitter=0.0)
        provider = AnthropicProvider(model="claude-test", api_key="sk-ant-test-0000", retry=retry_cfg)
        with patch(
            "src.brain.anthropic_provider.post_json",
            return_value={"model": "claude-test", "content": [{"type": "text", "text": "hi"}]},
        ) as mock_post:
            res = provider.generate([Message(Role.USER, "hi")])
        self.assertEqual(res.content, "hi")
        self.assertIs(mock_post.call_args.kwargs["retry"], retry_cfg)

    def test_cli_list_providers_and_show_config_hide_secrets(self) -> None:
        lp = subprocess.run(
            [sys.executable, "-m", "src.main", "--list-providers"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(lp.returncode, 0, lp.stderr)
        presets = json.loads(lp.stdout)
        self.assertIn("nvidia", presets)
        self.assertIn("openrouter", presets)

        sc = subprocess.run(
            [sys.executable, "-m", "src.main", "--provider", "nemotron", "--model", "custom/model", "--show-config"],
            cwd=PROJECT_ROOT,
            env={"PATH": "/usr/bin:/bin", "NVIDIA_API_KEY": "nvapi-must-never-print-999"},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(sc.returncode, 0, sc.stderr)
        cfg = json.loads(sc.stdout)
        self.assertEqual(cfg["provider"], "nvidia")
        self.assertEqual(cfg["cloud_model"], "custom/model")
        self.assertEqual(cfg["cloud_api_key"], "<set>")
        self.assertNotIn("nvapi-must-never-print-999", sc.stdout)

    def test_piper_and_elevenlabs_tts_remain_available(self) -> None:
        self.assertEqual(PiperTtsAdapter().name, "piper")
        self.assertEqual(ElevenLabsTtsAdapter().name, "elevenlabs")


if __name__ == "__main__":
    unittest.main()
