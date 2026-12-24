# Dependencies

## System Dependencies (Pre-existing)

| Dependency | Status | Installed Version / Path | Purpose |
| :--- | :--- | :--- | :--- |
| `Hyprland` / `hyprctl` | Present | `hyprland 0.57.2-5.1` (`/usr/bin/Hyprland`, `/usr/bin/hyprctl`) | Wayland compositor & IPC control (Lua config manager) |
| `grim` | Present | `grim 1.5.0-2.1` (`/usr/bin/grim`) | Wayland screenshots & `grim -T` window-self capture |
| `wtype` | Present | `wtype 0.4-2.2` (`/usr/bin/wtype`) | Wayland virtual keyboard input required by Hypruse (`keyboard type`, `keyboard key`) |
| `busctl` (`systemd`) | Present | `systemd 262.3-1` (`/usr/bin/busctl`) | AT-SPI accessibility bus inspection & `ui`/`click_ui` |
| `uv` | Present | `uv 0.14.0-1.1` (`/usr/bin/uv`) | Isolated Python tool installation & caching |
| `python` (system) | Present | `python 3.14.10-4` (`/usr/bin/python3`) | System Python (not used by `hypruse` venv) |
| `python` (`uv`-managed) | Present | `cpython-3.12.14` (`~/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu`) | Pre-existing runtime linked by `tools/hypruse/bin/python` |
| `fish` | Present | `fish 4.9.3` (`/usr/bin/fish`) | Shell runtime for `uninstall.fish` |
| `lua` / `luajit` | Present | `/usr/bin/lua`, `/usr/bin/luajit` | Lua interpreters present on system |
| `imagemagick` (`magick` / `convert`) | Present | `/usr/bin/magick`, `/usr/bin/convert` | Required by `hypruse marks` for numbered control overlays |
| `PipeWire` tools (`pw-record`, `pw-play`, `pactl`, `wpctl`) | Present | PipeWire `1.6.12` (`/usr/bin/pw-*`, `/usr/bin/pactl`, `/usr/bin/wpctl`) | Audio device discovery, mic capture, interruptible playback |
| `ALSA` / `ffmpeg` (`arecord`, `aplay`, `ffmpeg`) | Present | `/usr/bin/arecord`, `/usr/bin/aplay`, `/usr/bin/ffmpeg` | Audio utilities available on system |
| `PyGObject` (`gi`) + GTK 3.0 / 4.0 | Present | System Python (`gi`) | Used by `tests/disposable_gtk_app.py` verification window |
| `Quickshell` (`quickshell` / `qs`) | Present | `Quickshell 0.3.2` (`/usr/bin/quickshell`, `WlrLayershell`, `Quickshell.Io`) | Native Wayland floating orb & full-screen HUD (isolated from Caelestia) |
| `git` / `curl` | Present | `/usr/bin/git`, `/usr/bin/curl` | Standard developer utilities |

## Missing System Dependencies

None for Phases A–F3 (`hypruse doctor` passes all 11 checks, exit code `0`; Quickshell `0.3.2` present).

## Phase C–F3 Code Dependencies (`src/brain/`, `src/desktop/`, `src/runtime/`, `src/memory/`, `src/audit/`, `src/ui/`, `src/voice/`, `src/interfaces/`, `ui/quickshell/`)

**None added.** All Phase C–F3 Python modules and tests use only the Python standard library (`sqlite3`, `socket`, `threading`, etc.). The HUD uses pre-existing system `Quickshell 0.3.2` + QtQuick directly with zero `node`/`npm` or Chromium dependencies. No speech/LLM models were downloaded.

## Project-Local Dependencies (Isolated in `~/Documents/J.A.R.V.I.S/tools/hypruse`)

Installed by `uv tool install hypruse` with `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, and `UV_CACHE_DIR` scoped to the project workspace (`29` packages total):

| Package | Version |
| :--- | :--- |
| `hypruse` | `0.17.0` |
| `annotated-types` | `0.8.0` |
| `anyio` | `4.16.0` |
| `attrs` | `26.1.0` |
| `cffi` | `2.1.1` |
| `click` | `8.5.1` |
| `cryptography` | `51.0.1` |
| `h11` | `0.16.0` |
| `httpcore2` | `2.18.1` |
| `httpx2` | `2.18.1` |
| `idna` | `3.22` |
| `jsonschema` | `4.26.0` |
| `jsonschema-specifications` | `2025.9.1` |
| `mcp` | `2.4.1` |
| `mcp-types` | `2.4.1` |
| `opentelemetry-api` | `1.46.2` |
| `pycparser` | `3.12` |
| `pydantic` | `2.14.4` |
| `pydantic-core` | `2.50.5` |
| `pyjwt` | `2.15.1` |
| `python-multipart` | `0.0.37` |
| `referencing` | `0.37.0` |
| `rpds-py` | `2026.9.1` |
| `sse-starlette` | `4.0.1` |
| `starlette` | `1.11.2` |
| `truststore` | `0.10.5` |
| `typing-extensions` | `4.16.0` |
| `typing-inspection` | `0.4.5` |
| `uvicorn` | `0.58.0` |

*Note: `hypruse 0.17.0` requires Python `>=3.11`.*

## Phase F4.1 Local Voice Environment (Isolated in `~/Documents/J.A.R.V.I.S/tools/voice`)

Installed with `uv pip install` against the pre-existing `uv`-managed Python `3.12.14` (`32` packages total, `614 MB` on disk). Uses CPU ONNX / INT8 (`0 MB` GPU VRAM). Core packages:

| Package | Version | Purpose |
| :--- | :--- | :--- |
| `faster-whisper` | `1.2.1` | Local speech-to-text (`base.en`, CPU `int8`) |
| `av` | `18.1.1` | Pinned `<19` because `faster-whisper 1.2.1` passes `metadata_errors`, removed in PyAV 19 |
| `ctranslate2` | `4.9.4` | Quantized Transformer inference backend |
| `onnxruntime` | `1.32.0` | CPU ONNX Runtime for Piper & openWakeWord |
| `openwakeword` | `0.4.0` | Local `hey_jarvis_v0.1` wake-word detection |
| `piper-tts` | `1.9.2` | Local neural TTS CLI (`tools/voice/bin/piper`) |
| `numpy` | `2.5.5` | Audio array handling |
| `scipy` | `1.18.1` | Signal processing dependency for openWakeWord |
| `huggingface-hub` | `2.8.0` | Model download utility (cache in `cache/hf/`) |

### Phase F5 Upstream Pipecat Stack (added in `tools/voice/`)

Pinned to match `NVIDIA-AI-Blueprints/nemotron-voice-agent v2.4.0`:

| Package | Version | Purpose |
| :--- | :--- | :--- |
| `pipecat-ai[nvidia,silero,openai,moonshine,kokoro,local]` | `1.15.0` | Upstream streaming voice pipeline, Silero VAD, turn detection, interruptions, latency observer |
| `nvidia-riva-client` | `2.29.0` | gRPC client for Nemotron ASR Streaming & Magpie TTS |
| `moonshine-voice` | `0.1.6` | Local CPU streaming STT (`small-streaming`, MIT English) |
| `kokoro-onnx` | `0.6.1` | Local natural ONNX TTS (`kokoro-v1.0.onnx`, 0 MB VRAM) |
| `openai` | `3.76.1` | Streaming LLM client used by `NvidiaLLMService` |
| `pyaudio` | `0.2.14` | PortAudio binding (headers & `libportaudio.so.2` already present on system) |
| `protobuf` | `6.33.6` | Pinned for `nvidia-riva-client` & Blueprint compatibility |

### Downloaded Local Voice Models (`~/Documents/J.A.R.V.I.S/models/`, git-ignored)

| Path | Size | Purpose |
| :--- | :--- | :--- |
| `models/moonshine/` | `138 MB` | Moonshine `small-streaming-en` (Phase F5 local STT fallback) |
| `models/kokoro/{kokoro-v1.0.onnx,voices-v1.0.bin}` | `338 MB` | Kokoro v1.0 ONNX natural voices (Phase F5 local TTS fallback, default `bm_george`) |
| `models/whisper/base.en/` | `141 MB` | Faster-Whisper `base.en` INT8 STT (retained legacy fallback) |
| `models/piper/en_US-lessac-medium.onnx{,.json}` | `61 MB` | Piper English medium voice (retained legacy fallback) |
| `models/openwakeword/{hey_jarvis_v0.1,melspectrogram,embedding_model}.onnx` | `3.6 MB` | Bundled openWakeWord `0.4.0` ONNX models copied into `models/` |

## Optional / Future Phase Dependencies (Not Yet Installed)

Planned for subsequent phases:

- **Voice (Cloud, optional):** ElevenLabs HTTPS adapter is already built in using Python stdlib (`ELEVENLABS_API_KEY` not required).
- **LLM & Vision:** Local fallback runtime (`ollama` / `llama.cpp` server sized for 8 GB VRAM) — not installed yet.
- **Automation & Integrations:** Browser research tools (Playwright/CDP), document readers, email integration.
- **Accessibility flags (optional):** `--force-renderer-accessibility` + `hypruse a11y on` for Electron/Chromium apps that do not expose AT-SPI trees by default (e.g., Spotify, VS Code).
