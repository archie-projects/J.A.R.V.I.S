"""Terminal voice-mode interface connected to the Phase D JarvisOrchestrator.

Displays live states ([LISTENING], [TRANSCRIBING], [THINKING], [SPEAKING]),
supports push-to-talk (Enter), device discovery, and model-requirement info.
Does not install packages, download models, or alter system audio settings.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from src.interfaces.cli import build_orchestrator
from src.runtime import RuntimeConfig, load_dotenv
from src.voice import (
    CANDIDATE_MODELS,
    AudioDeviceError,
    ElevenLabsTtsAdapter,
    EnergyVad,
    FasterWhisperAdapter,
    KokoroTtsAdapter,
    MockAudioPlayer,
    MockSttEngine,
    MockTtsEngine,
    OpenWakeWordAdapter,
    PipeWireAudioInput,
    PipeWireAudioPlayer,
    PiperTtsAdapter,
    PushToTalkTrigger,
    SileroVadAdapter,
    SttEngine,
    TranscriptWakeWord,
    TtsEngine,
    VadEngine,
    VoiceConfig,
    VoiceSession,
    VoiceState,
    WakeWordEngine,
    WhisperCppAdapter,
    list_audio_devices,
)


def _build_stt(cfg: VoiceConfig) -> SttEngine:
    if cfg.stt_engine == "faster_whisper":
        return FasterWhisperAdapter(
            model_size=cfg.stt_model_size,
            model_path=cfg.stt_model_path,
            device=cfg.stt_device,
            compute_type=cfg.stt_compute_type,
        )
    if cfg.stt_engine == "whisper_cpp":
        return WhisperCppAdapter(
            binary=cfg.whisper_cpp_bin,
            model_path=cfg.stt_model_path,
        )
    return MockSttEngine(["Hello JARVIS."])


def _build_tts(cfg: VoiceConfig) -> TtsEngine:
    if cfg.tts_engine == "piper":
        return PiperTtsAdapter(binary=cfg.piper_bin, model_path=cfg.piper_model_path)
    if cfg.tts_engine == "kokoro":
        return KokoroTtsAdapter(model_path=cfg.kokoro_model_path, voice=cfg.tts_voice or "af_heart")
    if cfg.tts_engine == "elevenlabs":
        return ElevenLabsTtsAdapter(
            api_key=cfg.elevenlabs_api_key,
            voice_id=cfg.elevenlabs_voice_id,
            model_id=cfg.elevenlabs_model_id,
        )
    return MockTtsEngine()


def _build_vad(cfg: VoiceConfig) -> VadEngine:
    if cfg.vad_engine == "silero":
        return SileroVadAdapter()
    return EnergyVad(threshold=cfg.vad_threshold)


def _build_wake(cfg: VoiceConfig) -> WakeWordEngine:
    if cfg.wake_word_engine == "openwakeword":
        return OpenWakeWordAdapter(
            wake_phrase=cfg.wake_phrase,
            model_path=cfg.wake_model_path,
        )
    if cfg.wake_word_engine == "transcript":
        return TranscriptWakeWord(wake_phrase=cfg.wake_phrase)
    return PushToTalkTrigger(wake_phrase=cfg.wake_phrase)


def _print_state(state: VoiceState, detail: str) -> None:
    suffix = f" {detail}" if detail else ""
    print(f"[{state.value.upper()}]{suffix}", flush=True)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis-voice",
        description="Standalone J.A.R.V.I.S. terminal voice mode (push-to-talk first).",
    )
    parser.add_argument("--list-devices", action="store_true", help="List detected audio inputs/outputs and exit.")
    parser.add_argument("--show-config", action="store_true", help="Show redacted voice config and exit.")
    parser.add_argument("--show-models", action="store_true", help="Show candidate local model sizes/VRAM and exit.")
    parser.add_argument("--provider", default=None, help="Override JARVIS_PROVIDER for the orchestrator.")
    parser.add_argument("--env-file", default=None, help="Optional .env path.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    env_path = Path(args.env_file) if args.env_file else Path(__file__).resolve().parents[2] / ".env"
    merged_env = dict(load_dotenv(env_path))
    import os
    merged_env.update(os.environ)

    voice_cfg = VoiceConfig.from_env(merged_env)
    runtime_cfg = RuntimeConfig.from_env(
        env=merged_env,
        env_file=None,
        provider_override=args.provider,
    )

    if args.show_config:
        print(json.dumps({"voice": voice_cfg.safe_dict(), "runtime": runtime_cfg.safe_dict()}, indent=2))
        return 0

    if args.show_models:
        print(json.dumps(CANDIDATE_MODELS, indent=2))
        return 0

    if args.list_devices:
        try:
            inputs, outputs = list_audio_devices()
        except AudioDeviceError as exc:
            print(f"Audio discovery error: {exc}", file=sys.stderr)
            return 1
        print("Input devices:")
        for d in inputs:
            mark = "*" if d.is_default else " "
            print(f"  {mark} [{d.id}] {d.name} ({d.sample_spec}, {d.state})")
        print("Output devices:")
        for d in outputs:
            mark = "*" if d.is_default else " "
            print(f"  {mark} [{d.id}] {d.name} ({d.sample_spec}, {d.state})")
        return 0

    orchestrator = build_orchestrator(runtime_cfg, interactive_approval=True)
    audio_in = PipeWireAudioInput(
        device=voice_cfg.input_device,
        sample_rate=voice_cfg.sample_rate,
        channels=voice_cfg.channels,
    )
    audio_out = (
        MockAudioPlayer()
        if voice_cfg.tts_engine == "mock"
        else PipeWireAudioPlayer(device=voice_cfg.output_device)
    )
    session = VoiceSession(
        orchestrator,
        audio_input=audio_in,
        audio_player=audio_out,
        vad=_build_vad(voice_cfg),
        stt=_build_stt(voice_cfg),
        tts=_build_tts(voice_cfg),
        wake_word=_build_wake(voice_cfg),
        config=voice_cfg,
        on_state=_print_state,
    )

    print(
        f"J.A.R.V.I.S. voice mode ready (stt={voice_cfg.stt_engine}, "
        f"tts={voice_cfg.tts_engine}, wake={voice_cfg.wake_word_engine}). "
        "Press Enter to talk, type 'q' to quit, Ctrl+C to interrupt/exit."
    )
    try:
        while True:
            try:
                cmd = input("\n[PUSH-TO-TALK] Press Enter (or 'q' to quit): ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                break
            if cmd in ("q", "quit", "exit"):
                break
            outcome = session.run_turn()
            if outcome.error:
                print(f"Voice error: {outcome.error}")
            elif outcome.transcript:
                print(f"You (voice)> {outcome.transcript}")
            if outcome.reply:
                print(f"J.A.R.V.I.S.> {outcome.reply}")
    finally:
        session.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
