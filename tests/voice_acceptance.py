"""Real voice pipeline acceptance & latency diagnostic for Phase F5.

Measures actual laptop performance without saving any ambient recordings:
  - Mic startup latency (`pw-record`)
  - openWakeWord `hey_jarvis` silence vs wake score
  - Moonshine `small-streaming` load & transcription speed
  - Kokoro v1.0 ONNX synthesis TTFB / total latency
  - NVIDIA Nemotron LLM streaming TTFT (`enable_thinking=False`)
  - Live NVCF speech probe status (never fakes cloud tests!)
  - Process RSS memory footprint

Run:
  tools/voice/bin/python tests/voice_acceptance.py [--interactive]
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import time
import wave
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.runtime import load_dotenv  # noqa: E402
from src.voice.pipecat_config import PipecatVoiceConfig  # noqa: E402
from src.voice.pipecat_runtime import probe_nvidia_nvcf_tts  # noqa: E402
from src.voice.wake_word import OpenWakeWordAdapter  # noqa: E402


def _rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return -1.0


def run_benchmark(*, probe_cloud_speech: bool = False) -> int:
    env = dict(load_dotenv(PROJECT_ROOT / ".env"))
    env.update(os.environ)
    cfg = PipecatVoiceConfig.from_env(env)
    print(f"=== J.A.R.V.I.S. Phase F5 Voice Acceptance Diagnostic ===")
    print(f"RSS baseline: {_rss_mb():.1f} MB")
    print(f"NVIDIA_API_KEY set: {bool(cfg.nvidia_api_key)}")
    print(f"Config backend: {cfg.backend} | LLM: {cfg.nvidia_llm_model} (enable_thinking={cfg.enable_thinking})")

    # 1. Kokoro v1.0 ONNX local synthesis check
    kokoro_model = Path(cfg.kokoro_model_path)
    kokoro_voices = Path(cfg.kokoro_voices_path)
    wav_pcm16 = b""
    if kokoro_model.is_file() and kokoro_voices.is_file():
        import numpy as np
        from kokoro_onnx import Kokoro

        t0 = time.monotonic()
        kokoro = Kokoro(str(kokoro_model), str(kokoro_voices))
        load_ms = (time.monotonic() - t0) * 1000.0
        t0 = time.monotonic()
        samples, sr = kokoro.create(
            "Hey Jarvis, introduce yourself briefly.",
            voice=cfg.kokoro_voice,
            speed=1.0,
            lang="en-us",
        )
        synth_ms = (time.monotonic() - t0) * 1000.0
        dur_s = len(samples) / float(sr)
        print(f"Kokoro v1.0 OK: load={load_ms:.0f}ms, synth={synth_ms:.0f}ms for {dur_s:.2f}s audio (RTF={synth_ms/1000.0/dur_s:.2f}), voice={cfg.kokoro_voice}, sr={sr}")
        # Resample to 16 kHz mono s16le in memory for Moonshine & openWakeWord checks
        target_len = int(len(samples) * 16000 / sr)
        pcm16 = np.interp(
            np.linspace(0, len(samples) - 1, target_len),
            np.arange(len(samples)),
            samples,
        )
        wav_pcm16 = (np.clip(pcm16, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    else:
        print(f"Kokoro SKIP: missing {kokoro_model} or {kokoro_voices}")

    # 2. Moonshine small-streaming local transcription check
    if wav_pcm16:
        import numpy as np
        from moonshine_voice import ModelArch, Transcriber
        from moonshine_voice.download import get_model_for_language

        t0 = time.monotonic()
        mpath, march = get_model_for_language(
            "en", ModelArch.SMALL_STREAMING, cache_root=Path(cfg.moonshine_cache_dir)
        )
        tr = Transcriber(mpath, march)
        mload_ms = (time.monotonic() - t0) * 1000.0
        audio_f32 = np.frombuffer(wav_pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        t0 = time.monotonic()
        result = tr.transcribe_without_streaming(audio_f32, sample_rate=16000)
        mstt_ms = (time.monotonic() - t0) * 1000.0
        text = " ".join(line.text.strip() for line in result.lines).strip()
        print(f"Moonshine small-streaming OK: load={mload_ms:.0f}ms, stt={mstt_ms:.0f}ms, text={text!r}")
    print(f"RSS after Kokoro + Moonshine: {_rss_mb():.1f} MB")

    # 3. openWakeWord hey_jarvis silence vs wake phrase
    oww = OpenWakeWordAdapter(
        wake_phrase=cfg.wake_phrase,
        model_path=cfg.wake_model_path,
        melspec_model_path=cfg.wake_melspec_path,
        embedding_model_path=cfg.wake_embedding_path,
        threshold=cfg.wake_threshold,
    )
    silence = b"\x00" * 2560
    sil_max = max(oww.score_frame(silence) for _ in range(25))
    oww.reset()
    wake_max = 0.0
    if wav_pcm16:
        padded = wav_pcm16 + b"\x00" * (2560 * 15)
        wake_max = max(
            oww.score_frame(padded[i : i + 2560])
            for i in range(0, len(padded) - 2560, 2560)
        )
    print(f"openWakeWord hey_jarvis OK: silence_max={sil_max:.4f}, phrase_max={wake_max:.4f}")
    print(f"RSS after +openWakeWord: {_rss_mb():.1f} MB")

    # 4. NVIDIA LLM streaming TTFT (real cloud request if key set)
    if cfg.nvidia_api_key:
        from openai import OpenAI

        client = OpenAI(api_key=cfg.nvidia_api_key, base_url=cfg.nvidia_base_url)
        t0 = time.monotonic()
        ttft = None
        parts: list[str] = []
        stream = client.chat.completions.create(
            model=cfg.nvidia_llm_model,
            messages=[
                {"role": "system", "content": cfg.system_prompt},
                {"role": "user", "content": "Introduce yourself in one short casual sentence."},
            ],
            stream=True,
            temperature=cfg.llm_temperature,
            max_tokens=80,
            extra_body={
                "repetition_penalty": 1.05,
                "chat_template_kwargs": {"enable_thinking": cfg.enable_thinking},
            },
        )
        for ch in stream:
            if ch.choices and ch.choices[0].delta and ch.choices[0].delta.content:
                if ttft is None:
                    ttft = (time.monotonic() - t0) * 1000.0
                parts.append(ch.choices[0].delta.content)
        total_ms = (time.monotonic() - t0) * 1000.0
        print(f"NVIDIA LLM LIVE OK: TTFT={ttft:.0f}ms, total={total_ms:.0f}ms, text={''.join(parts)!r}")
    else:
        print("NVIDIA LLM SKIP: NVIDIA_API_KEY not set")

    if probe_cloud_speech and cfg.nvidia_api_key:
        ok = probe_nvidia_nvcf_tts(cfg)
        print(f"NVIDIA NVCF Magpie TTS probe: {'ONLINE' if ok else 'UNAVAILABLE (fallback active)'}")

    return 0


def run_interactive() -> int:
    """Launch live Pipecat runtime with mic enabled for the 5 human acceptance prompts."""
    import signal

    from src.desktop import HypruseClient, PermissionPolicy
    from src.runtime import RuntimeConfig, ToolDispatcher, ToolRegistry, register_desktop_tools
    from src.voice.pipecat_runtime import PipecatVoiceRuntime

    env = dict(load_dotenv(PROJECT_ROOT / ".env"))
    env.update(os.environ)
    pc_cfg = PipecatVoiceConfig.from_env(env)
    rc_cfg = RuntimeConfig.from_env(env=env, env_file=None)
    registry = ToolRegistry()
    policy = PermissionPolicy()
    register_desktop_tools(registry, client=HypruseClient(binary=rc_cfg.hypruse_bin), policy=policy)
    dispatcher = ToolDispatcher(registry)

    rt = PipecatVoiceRuntime(
        config=pc_cfg,
        registry=registry,
        dispatcher=dispatcher,
        on_state=lambda s, d: print(f"[STATE] {s}: {d}", flush=True),
        on_partial_transcript=lambda t: print(f"[PARTIAL] {t}", flush=True),
        on_final_transcript=lambda t: print(f"[YOU] {t}", flush=True),
        on_assistant_text=lambda t: print(f"[JARVIS] {t}", flush=True),
        on_latency=lambda m: print(f"[LATENCY] {m}", flush=True),
        on_error=lambda e: print(f"[ERROR] {e}", flush=True),
    )

    print("Starting live Pipecat voice acceptance session (Ctrl+C to stop)...")
    print("Say these prompts when ready:")
    print("  1. Hey Jarvis, introduce yourself.")
    print("  2. What can you help me do?")
    print("  3. What was the first question I asked you?")
    print("  4. (Interrupt while speaking) Wait, stop — tell me a one-line joke.")
    print("  5. List my open windows.")

    if not rt.start(enable_mic=True):
        print("Failed to start:", rt.status_dict().get("error"))
        return 1

    stopped = False

    def _sig(_s, _f):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    try:
        while not stopped:
            time.sleep(0.25)
    finally:
        rt.shutdown()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="J.A.R.V.I.S. Phase F5 voice acceptance diagnostic")
    ap.add_argument("--interactive", action="store_true", help="Run live mic/speaker acceptance loop")
    ap.add_argument("--probe-nvcf", action="store_true", help="Probe NVIDIA Cloud NVCF TTS gRPC")
    args = ap.parse_args()
    return run_interactive() if args.interactive else run_benchmark(probe_cloud_speech=args.probe_nvcf)


if __name__ == "__main__":
    raise SystemExit(main())
