# J.A.R.V.I.S

A hybrid, cloud-first voice-controlled Linux desktop assistant with local fallback, built specifically for CachyOS running Hyprland (Wayland) and Caelestia shell.

## Target Environment

- **OS:** CachyOS (kernel `7.3.9-1-cachyos`, `x86_64`)
- **Compositor:** Hyprland `0.57.2` (native Lua configuration manager via `~/.config/hypr/hyprland.lua`)
- **Shell:** Caelestia shell (`quickshell` / `caelestia-drawers`)
- **Display Server:** Wayland
- **Hardware:** NVIDIA GeForce RTX 5050 Laptop GPU (8 GB VRAM, `8151 MiB`), 16 GB RAM (`15Gi`)
- **Project Root:** `~/Documents/J.A.R.V.I.S`

## Architecture & Planned Capabilities

- **Voice Pipeline:** Local wake word & speech recognition (STT), local TTS, with optional cloud voice (e.g., ElevenLabs).
- **Intelligence:** Cloud LLM models first with local model fallback sized for 8 GB VRAM / 16 GB RAM.
- **UI:** Floating animated orb and full-screen HUD.
- **Desktop Control (Phase A):** Native Wayland desktop observation and control via **Hypruse** (`0.17.0`) over Hyprland IPC, Wayland virtual pointer/keyboard, `grim`, and AT-SPI accessibility bus (`busctl`).
- **Additional Capabilities:** Browser research, file/document reading, coding assistance, persistent memory, email integration, and multi-step desktop automation.

## Workspace Layout

```text
~/Documents/J.A.R.V.I.S/
├── bin/                   # Project-local executables (hypruse symlink)
├── cache/                 # Project-local download cache (UV_CACHE_DIR)
├── config/                # Future J.A.R.V.I.S configuration (currently empty)
├── logs/                  # Future runtime logs (currently empty)
├── models/                # Future local AI/voice models (currently empty)
├── src/
│   ├── agent/             # General AgentLoop, AsyncTaskRunner, checkpoints, circuit breakers (Milestones C, I)
│   ├── audit/             # Append-only SQLite safety/action audit & redactor (Phase F2)
│   ├── brain/             # Provider interface, ConversationTracker, router w/ CB (Phases D–F1, H, I)
│   ├── desktop/           # Policy-gated Hypruse adapter & MCP config (Phase C)
│   ├── documents/         # Isolated PDF/DOCX/XLSX/CSV document intelligence (Milestone E)
│   ├── exec/              # Risk-classified runner + opt-in bubblewrap helper (Milestones E, I)
│   ├── files/             # FilesystemPolicy & verified file operations (Milestone E)
│   ├── interfaces/        # Text CLI, voice CLI & HUD Unix-socket IPC server (Phases D–F3)
│   ├── mcp/               # Universal stdlib JSON-RPC 2.0 MCP Client Hub (Milestones A, I)
│   ├── memory/            # Local SQLite memory store w/ provenance & superseding (Phase F2, Milestone F)
│   ├── monitors/          # Proactive monitoring engine & notification router (Milestone G)
│   ├── runtime/           # Config, unified system_assembly, tool registry, dispatcher, approvals (D–J)
│   ├── scheduler/         # Persistent DST-safe SQLite TaskScheduler (Milestone F)
│   ├── skills/            # Dynamic declarative SKILL.md registry (Milestone F)
│   ├── specialists/       # Scoped specialist delegation (Milestone F)
│   ├── system/            # Read-only Linux system awareness (Milestone E)
│   ├── ui/                # NDJSON IPC protocol & HudBridgeService (Phase F3–Milestone I)
│   ├── vision/            # Local-first Tesseract OCR & consent-gated VL (Milestone H)
│   ├── voice/             # PipeWire/Pipecat voice pipeline & VoiceCuePlayer (Phases E–F5, H)
│   ├── web/               # SSRF-safe web search & extraction (Milestone D)
│   └── main.py            # Entry point (`python3 -m src.main`)
├── ui/
│   └── quickshell/        # Native Wayland floating Orb & full-screen HUD (Phase F3)
├── tests/                 # Unit & integration tests + disposable GTK 3 app
├── tools/                 # Isolated tool environments (tools/hypruse)
├── .env.example           # Placeholder environment config template (copy to .env)
├── ARCHITECTURE.md        # Full standalone J.A.R.V.I.S runtime architecture
├── DEPENDENCIES.md        # System, project-local, and remaining dependencies
├── INSTALLATION.md        # Exact install steps, verification, and caveats
├── install-manifest.txt   # Record of installed project-owned & pre-existing items
├── README.md              # Project overview
├── THIRD_PARTY_NOTICES.md # Third-party attribution notes
└── uninstall.fish         # Safe project-scoped uninstaller (fish)
```

## Quick Start (Standalone CLI — Mock Mode)

Run J.A.R.V.I.S. independently from the project root without any API key:

```fish
cd ~/Documents/J.A.R.V.I.S
python3 -m src.main
```

Persistent memory & action audit commands (local SQLite in `config/`, git-ignored):

```fish
python3 -m src.main --memory-list
python3 -m src.main --memory-search "project preferences"
python3 -m src.main --memory-add "Prefer concise markdown responses" --memory-category preference
python3 -m src.main --memory-delete <id>
python3 -m src.main --audit-recent
python3 -m src.main --audit-export audit-report.json
```

Voice terminal mode (push-to-talk, device discovery, model budget reference):

```fish
python3 -m src.interfaces.voice_cli --list-devices
python3 -m src.interfaces.voice_cli --show-models
python3 -m src.interfaces.voice_cli
```

Useful options:

```fish
python3 -m src.main --show-config
python3 -m src.main --list-providers
python3 -m src.main --provider mock --once "Show me my open windows."
python3 -m src.main --debug
```

To configure a cloud provider (**NVIDIA Nemotron**, **OpenRouter**, OpenAI, Gemini OpenAI-compat, Anthropic), a local Ollama / `llama.cpp` fallback, or optional voice engines (local Piper / optional ElevenLabs), copy `.env.example` to `.env` (git-ignored) and set the relevant values. Cloud HTTP requests automatically apply timeouts, bounded retries, exponential backoff, and `Retry-After` handling on `429`/`5xx`/network errors, then fall back to the local model when enabled.

## Floating Orb & Full-Screen HUD (Phases F3 & F3.1 — Native Quickshell)

Launch the isolated J.A.R.V.I.S. floating orb and full-screen HUD (starts the `0600` Unix-socket IPC server automatically using `tools/voice/bin/python` when available, stops both cleanly on `Ctrl+C`, never modifies Caelestia or Hyprland):

```fish
fish ~/Documents/J.A.R.V.I.S/ui/quickshell/launch-hud.fish
```

To enable the real local hybrid voice pipeline (microphone starts **OFF** unless you click the mic control in the HUD or pass `--enable-mic`), configure `.env`:

```ini
JARVIS_PROVIDER=nvidia
NVIDIA_API_KEY=<your key — keep in local .env only>
JARVIS_CLOUD_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
JARVIS_WAKE_ENGINE=openwakeword
JARVIS_STT_ENGINE=faster_whisper
JARVIS_TTS_ENGINE=piper
```

- **Orb controls:** Left-click toggles the full-screen HUD; drag repositions; right-click toggles visual effects (`FX: ON/OFF`). A red badge appears if any approval card is pending.
- **HUD keyboard shortcuts:** `Esc` closes the HUD; `Enter` submits the command/search/memory input.
- **IPC security:** Local owner-only (`0600`) Unix-domain socket (`$XDG_RUNTIME_DIR/jarvis-hud.sock`), validated NDJSON capped at `64 KiB`, zero network/LAN ports. Pending approvals fail closed (denied) on timeout or disconnect.

## Current Status (Phases F3.1 & F4.1 Complete — Holographic HUD + Hybrid Wake-Word Voice)

- **Phases A–E:** Complete (`hypruse 0.17.0`, `wtype`, desktop layer, core runtime, modular voice adapters).
- **Phase F1:** Complete (NVIDIA Nemotron & OpenRouter presets, retries, exponential backoff, fallback).
- **Phase F2:** Complete (`src/memory/` explicit SQLite memory with secret rejection; `src/audit/` append-only SQLite audit log; CLI commands `--memory-*` and `--audit-*`).
- **Phases F3 & F3.1:** Complete (`src/ui/` secure Unix-socket NDJSON bridge + `src/interfaces/hud_server.py` + redesigned Quickshell `ui/quickshell/` floating 3D energy-sphere orb & frosted glass HUD with collapsible panels, approval cards, live memory/audit panels, voice/mic/amplitude controls, and `FX: ON/OFF`).
- **Phase F4.1:** Complete (isolated Python `3.12` `tools/voice/` environment with `faster-whisper 1.2.1` + `av 18.1.1`, `piper-tts 1.9.2`, and `openwakeword 0.4.0`; local models under `models/`; continuous in-memory `WakeWordListener` with cooldown, pause/resume, reconnect, and sentence-chunked interruptible TTS; verified NVIDIA catalog model `nvidia/nemotron-3.5-lightning-30b-a3b`).
- **Next milestones:** Live NVIDIA API test once the user configures `NVIDIA_API_KEY` locally in `.env`, plus browser automation, document reader, and email integration.
- **Installed:** `hypruse 0.17.0` (`tools/hypruse`, symlinked at `bin/hypruse`), isolated voice runtime (`tools/voice`, Python `3.12.14`, `614M`), local models (`models/whisper/base.en` `141M`, `models/piper/en_US-lessac-medium.onnx` `61M`, `models/openwakeword/` `3.6M`). System packages `wtype 0.4-2.2` and pre-existing `quickshell 0.3.2`.
- **Verified Working:**
  - `hypruse doctor` passed all 11 checks (`EXIT=0`).
  - Live `quickshell -p ui/quickshell` redesign verified via `grim` screenshots and `qmllint` (`EXIT=0`).
  - Real local voice round-trip verified on CPU (`0 MB` VRAM, `655.7 MB` RSS with Whisper + OpenWakeWord loaded): Piper synthesized `"Hey Jarvis, what time is it?"` (`532 ms`), Faster-Whisper `base.en` INT8 transcribed it verbatim (`382 ms` warm), OpenWakeWord scored silence `0.0001` vs. synthesized wake phrase `0.9987`.
  - Live PipeWire device discovery and single-frame in-memory mic capture verified (discarded immediately; no ambient recordings saved).
  - Full automated suite (`python3 -m unittest discover -s tests -v`): **93/93 passed** (`19/19` voice tests also passed under `tools/voice/bin/python`).
  - **Not live-tested yet:** Live NVIDIA API chat completion (`NVIDIA_API_KEY` is intentionally unset) and live spoken-aloud microphone wake-word triggering (Bluetooth Realme Buds T310 were disconnected during this test run).
- **Architecture:** See [ARCHITECTURE.md](ARCHITECTURE.md) for the standalone J.A.R.V.I.S runtime design (separate from Antigravity, the development agent).
- **Not Modified:** No Hyprland config files, Caelestia config, Fish config, PipeWire config, shell PATH, or startup entries have been modified.

## Documentation & Maintenance

- System architecture & roadmap: [ARCHITECTURE.md](ARCHITECTURE.md)
- Desktop-control layer docs: [src/desktop/README.md](src/desktop/README.md)
- Installation details and Hyprland `0.57.2` Lua compatibility notes: [INSTALLATION.md](INSTALLATION.md)
- Dependency inventory and status: [DEPENDENCIES.md](DEPENDENCIES.md)
- Exact installed file manifest: [install-manifest.txt](install-manifest.txt)
- Safe uninstall:
  ```fish
  fish ~/Documents/J.A.R.V.I.S/uninstall.fish --dry-run
  fish ~/Documents/J.A.R.V.I.S/uninstall.fish
  ```
