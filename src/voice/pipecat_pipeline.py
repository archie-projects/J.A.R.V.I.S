# SPDX-FileCopyrightText: Copyright (c) 2026 J.A.R.V.I.S. Project
# SPDX-License-Identifier: Apache-2.0
#
# Speech text filter pattern adapted from NVIDIA-AI-Blueprints/nemotron-voice-agent
# v2.4.0 `nemotron_speech_text_filter.py` (Apache-2.0, Copyright (c) 2024-2026
# NVIDIA CORPORATION & AFFILIATES).

"""Upstream Pipecat voice pipeline builder for J.A.R.V.I.S.

Reuses Pipecat 1.15.0 directly:
  - Primary Cloud: NvidiaSTTService (Nemotron ASR Streaming) +
                   NvidiaLLMService (nvidia/nemotron-3.5-lightning-30b-a3b) +
                   NvidiaTTSService (Magpie TTS Multilingual @ 22050 Hz)
  - Local Fallback: MoonshineSTTService (small-streaming) +
                    KokoroTTSService (kokoro-v1.0.onnx @ 24000 Hz)
  - VAD / Turn Detection / Interruption / Latency: upstream Pipecat SileroVAD,
    LLMContextAggregatorPair, and UserBotLatencyObserver.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Callable

from .pipecat_config import PipecatVoiceConfig
from .pipecat_tools import register_jarvis_tools_with_llm

logger = logging.getLogger(__name__)

# Strip SSML tags, Markdown emphasis markers, and ARPAbet phoneme delimiters.
_TTS_RESERVED_RE = re.compile(r"<(?=[A-Za-z/!])|[*{}#`]")


async def nemotron_speech_text_transform(text: str, _text_type: object) -> str:
    """Sanitize LLM output for natural Magpie / Kokoro spoken synthesis."""
    return _TTS_RESERVED_RE.sub("", text)


def _create_nvidia_stt(config: PipecatVoiceConfig) -> Any:
    from pipecat.services.nvidia.stt import NvidiaSTTService, NvidiaSTTSettings

    return NvidiaSTTService(
        api_key=config.nvidia_api_key,
        server=config.asr_server,
        use_ssl=config.asr_server.endswith(":443"),
        model_function_map={
            "function_id": config.asr_function_id,
            "model_name": config.asr_model,
        },
        stop_history=320,
        settings=NvidiaSTTSettings(
            language=config.tts_language,
            automatic_punctuation=True,
            interim_results=True,
        ),
    )


def _create_nvidia_llm(config: PipecatVoiceConfig) -> Any:
    from pipecat.services.nvidia.llm import NvidiaLLMService, NvidiaLLMSettings

    settings = NvidiaLLMSettings(
        model=config.nvidia_llm_model,
        temperature=config.llm_temperature,
        max_tokens=config.llm_max_tokens,
        extra={
            "extra_body": {
                "repetition_penalty": 1.05,
                "chat_template_kwargs": {"enable_thinking": config.enable_thinking},
            }
        },
    )
    return NvidiaLLMService(
        api_key=config.nvidia_api_key,
        base_url=config.nvidia_base_url,
        settings=settings,
    )


def _create_nvidia_tts(config: PipecatVoiceConfig) -> Any:
    from pipecat.services.nvidia.tts import NvidiaTTSService, NvidiaTTSSettings

    return NvidiaTTSService(
        api_key=config.nvidia_api_key,
        server=config.tts_server,
        use_ssl=config.tts_server.endswith(":443"),
        sample_rate=config.audio_out_sample_rate,
        model_function_map={
            "function_id": config.tts_function_id,
            "model_name": config.tts_model,
        },
        settings=NvidiaTTSSettings(
            voice=config.tts_voice,
            language=config.tts_language,
        ),
        text_transforms=[("*", nemotron_speech_text_transform)],
    )


def _create_moonshine_stt(config: PipecatVoiceConfig) -> Any:
    """Create Pipecat MoonshineSTTService keeping model cache strictly under models/moonshine."""
    from pipecat.services.moonshine.stt import MoonshineSTTService, MoonshineSTTSettings
    from pipecat.transcriptions.language import Language

    cache_dir = Path(config.moonshine_cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    prev_cache = os.environ.get("MOONSHINE_VOICE_CACHE")
    os.environ["MOONSHINE_VOICE_CACHE"] = str(cache_dir)
    try:
        return MoonshineSTTService(
            settings=MoonshineSTTSettings(
                model=config.moonshine_model,
                language=Language.EN,
            ),
        )
    finally:
        if prev_cache is None:
            os.environ.pop("MOONSHINE_VOICE_CACHE", None)
        else:
            os.environ["MOONSHINE_VOICE_CACHE"] = prev_cache


def _create_kokoro_tts(config: PipecatVoiceConfig) -> Any:
    """Create Pipecat KokoroTTSService from local ONNX files under models/kokoro/."""
    from pipecat.services.kokoro.tts import KokoroTTSService, KokoroTTSSettings

    model_path = Path(config.kokoro_model_path)
    voices_path = Path(config.kokoro_voices_path)
    if not model_path.is_file() or not voices_path.is_file():
        raise FileNotFoundError(
            f"Kokoro model files missing ({model_path} / {voices_path})."
        )
    return KokoroTTSService(
        model_path=str(model_path),
        voices_path=str(voices_path),
        settings=KokoroTTSSettings(voice=config.kokoro_voice),
        text_transforms=[("*", nemotron_speech_text_transform)],
    )


def resolve_service_modes(
    config: PipecatVoiceConfig,
    *,
    nvidia_speech_ok: bool | None = None,
) -> tuple[str, str, str]:
    """Return `(stt_mode, llm_mode, tts_mode)` based on config & live probe status."""
    has_nv_key = bool(config.nvidia_api_key)
    local_kokoro_ready = (
        Path(config.kokoro_model_path).is_file()
        and Path(config.kokoro_voices_path).is_file()
    )

    if config.backend == "local":
        return "moonshine", ("nvidia" if has_nv_key else "local"), "kokoro"

    if config.backend == "nvidia":
        if not has_nv_key:
            raise ValueError("NVIDIA_API_KEY is required when JARVIS_PIPECAT_BACKEND=nvidia.")
        return "nvidia", "nvidia", "nvidia"

    # "auto": NVIDIA LLM when keyed; NVIDIA ASR/TTS when verified reachable, else Moonshine/Kokoro.
    use_cloud_speech = has_nv_key and (nvidia_speech_ok is True)
    stt_mode = "nvidia" if use_cloud_speech else "moonshine"
    tts_mode = "nvidia" if use_cloud_speech else ("kokoro" if local_kokoro_ready else "nvidia")
    llm_mode = "nvidia" if has_nv_key else "local"
    return stt_mode, llm_mode, tts_mode


def create_services(
    config: PipecatVoiceConfig,
    *,
    stt_mode: str,
    llm_mode: str,
    tts_mode: str,
) -> tuple[Any, Any, Any, int]:
    """Instantiate STT, LLM, TTS, and required output sample rate."""
    stt = _create_nvidia_stt(config) if stt_mode == "nvidia" else _create_moonshine_stt(config)
    if llm_mode == "nvidia":
        llm = _create_nvidia_llm(config)
    else:
        raise ValueError(
            "Local LLM backend is not installed yet; set NVIDIA_API_KEY in .env for cloud LLM."
        )
    if tts_mode == "nvidia":
        tts = _create_nvidia_tts(config)
        out_rate = config.audio_out_sample_rate  # 22050 Hz for Magpie
    else:
        tts = _create_kokoro_tts(config)
        out_rate = 24000  # Kokoro v1.0 native output rate
    return stt, llm, tts, out_rate


def build_event_observer(
    *,
    on_partial_transcript: Callable[[str], None] | None = None,
    on_final_transcript: Callable[[str], None] | None = None,
    on_assistant_text: Callable[[str], None] | None = None,
    on_state: Callable[[str, str], None] | None = None,
    on_activity: Callable[[], None] | None = None,
):
    """Lightweight Pipecat BaseObserver emitting transcripts, replies, and states."""
    from pipecat.frames.frames import (
        BotStartedSpeakingFrame,
        BotStoppedSpeakingFrame,
        InterimTranscriptionFrame,
        InterruptionFrame,
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        TextFrame,
        TranscriptionFrame,
        UserStartedSpeakingFrame,
        UserStoppedSpeakingFrame,
    )
    from pipecat.observers.base_observer import BaseObserver, FramePushed

    class JarvisHudObserver(BaseObserver):
        def __init__(self) -> None:
            super().__init__()
            self._reply_buf: list[str] = []
            self._seen_bot_ids: set[int] = set()

        async def on_push_frame(self, data: FramePushed) -> None:
            frame = data.frame
            fid = id(frame)
            if fid in self._seen_bot_ids:
                return

            if isinstance(frame, UserStartedSpeakingFrame):
                self._seen_bot_ids.add(fid)
                if on_activity:
                    on_activity()
                if on_state:
                    on_state("listening", "Listening...")
            elif isinstance(frame, UserStoppedSpeakingFrame):
                self._seen_bot_ids.add(fid)
                if on_activity:
                    on_activity()
                if on_state:
                    on_state("transcribing", "Processing speech...")
            elif isinstance(frame, InterimTranscriptionFrame):
                self._seen_bot_ids.add(fid)
                if frame.text and on_partial_transcript:
                    on_partial_transcript(frame.text)
            elif isinstance(frame, TranscriptionFrame):
                self._seen_bot_ids.add(fid)
                if frame.text and on_final_transcript:
                    on_final_transcript(frame.text)
                    if on_activity:
                        on_activity()
            elif isinstance(frame, LLMFullResponseStartFrame):
                self._seen_bot_ids.add(fid)
                self._reply_buf.clear()
                if on_state:
                    on_state("thinking", "Thinking...")
            elif isinstance(frame, TextFrame) and not isinstance(
                frame, (TranscriptionFrame, InterimTranscriptionFrame)
            ):
                # Capture streamed LLM text chunks only once.
                if "LLM" in type(data.source).__name__:
                    self._seen_bot_ids.add(fid)
                    if frame.text:
                        self._reply_buf.append(frame.text)
            elif isinstance(frame, LLMFullResponseEndFrame):
                self._seen_bot_ids.add(fid)
                full = "".join(self._reply_buf).strip()
                self._reply_buf.clear()
                if full and on_assistant_text:
                    on_assistant_text(full)
                    if on_activity:
                        on_activity()
            elif isinstance(frame, BotStartedSpeakingFrame):
                self._seen_bot_ids.add(fid)
                if on_activity:
                    on_activity()
                if on_state:
                    on_state("speaking", "Speaking...")
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self._seen_bot_ids.add(fid)
                if on_activity:
                    on_activity()
                if on_state:
                    on_state("idle", "Ready")
            elif isinstance(frame, InterruptionFrame):
                self._seen_bot_ids.add(fid)
                self._reply_buf.clear()
                if on_state:
                    on_state("listening", "Interrupted — listening")

            if len(self._seen_bot_ids) > 2048:
                self._seen_bot_ids.clear()

    return JarvisHudObserver()


def build_pipeline_bundle(
    *,
    config: PipecatVoiceConfig,
    transport: Any,
    registry: Any,
    dispatcher: Any,
    stt_mode: str,
    llm_mode: str,
    tts_mode: str,
    memory_context: str = "",
    observers: list[Any] | None = None,
    on_tool_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Assemble the upstream Pipecat Pipeline, Worker, Context, and tools."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams
    from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )

    stt, llm, tts, out_rate = create_services(
        config, stt_mode=stt_mode, llm_mode=llm_mode, tts_mode=tts_mode
    )

    tools_schema, tool_names = register_jarvis_tools_with_llm(
        llm, registry, dispatcher, on_tool_event=on_tool_event
    )

    sys_prompt = config.system_prompt
    if memory_context.strip():
        sys_prompt = f"{sys_prompt}\n\nRelevant saved memories:\n{memory_context.strip()}"

    messages = [{"role": "system", "content": sys_prompt}]
    context = LLMContext(messages, tools=tools_schema) if tools_schema is not None else LLMContext(messages)

    vad = SileroVADAnalyzer(params=VADParams(stop_secs=0.45))
    user_params = LLMUserAggregatorParams(vad_analyzer=vad)
    user_agg, assistant_agg = LLMContextAggregatorPair(context, user_params=user_params)

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_agg,
            llm,
            tts,
            transport.output(),
            assistant_agg,
        ]
    )

    latency_observer = UserBotLatencyObserver()
    all_observers = [latency_observer, *(observers or [])]

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=config.audio_in_sample_rate,
            audio_out_sample_rate=out_rate,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=all_observers,
    )

    return {
        "worker": worker,
        "pipeline": pipeline,
        "context": context,
        "stt": stt,
        "llm": llm,
        "tts": tts,
        "vad": vad,
        "user_aggregator": user_agg,
        "assistant_aggregator": assistant_agg,
        "latency_observer": latency_observer,
        "tool_names": tool_names,
        "modes": {"stt": stt_mode, "llm": llm_mode, "tts": tts_mode},
        "audio_out_sample_rate": out_rate,
    }
