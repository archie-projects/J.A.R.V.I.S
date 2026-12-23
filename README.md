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
│   ├── audit/             # Append-only SQLite safety/action audit & redactor (Phase F2)
│   ├── brain/             # Provider interface, context, presets, retry/backoff adapters (Phases D, F1)
│   ├── desktop/           # Policy-gated Hypruse adapter & MCP config (Phase C)
│   ├── interfaces/        # Interactive text CLI & terminal voice mode (Phases D–F2)
│   ├── memory/            # Local SQLite explicit persistent memory store (Phase F2)
│   ├── runtime/           # Config, tool registry, dispatcher, approvals, orchestrator (Phases D–F2)
│   ├── voice/             # Audio devices, PipeWire I/O, VAD, wake word, STT, TTS, session (Phase E)
│   └── main.py            # Entry point (`python3 -m src.main`)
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

## Current Status (Phase F2 Complete — Persistent Memory + Action Audit)

- **Phases A–E:** Complete (`hypruse 0.17.0`, `wtype`, desktop layer, core runtime, modular voice adapters).
- **Phase F1:** Complete (NVIDIA Nemotron & OpenRouter presets, retries, exponential backoff, fallback).
- **Phase F2:** Complete (`src/memory/` explicit SQLite memory with secret rejection, deduplication, expiration & bounded context recall; `src/audit/` append-only SQLite audit log with Luhn/OTP/env secret redaction, image/clipboard stripping & fail-safe logging; CLI commands `--memory-*` and `--audit-*`).
- **Next milestone:** Floating orb + full-screen HUD (approval cards, live state, Caelestia-aligned visuals).
- **Later milestones:** Browser automation, document reader, email integration, and approved local speech/LLM models.
- **Installed:** `hypruse 0.17.0` (isolated via `uv` into `tools/hypruse`, symlinked at `bin/hypruse`, cache in `cache/`). System package `wtype 0.4-2.2` installed separately by the user. Zero extra third-party dependencies or models were downloaded in Phases C–F2.
- **Verified Working:**
  - `hypruse doctor` passed all 11 checks (`EXIT=0`).
  - Live standalone CLI observation smoke test & PipeWire audio device discovery.
  - Full automated suite (`python3 -m unittest discover -s tests -v`): **83/83 passed**.
- **Voice Subsystem:** Modular `src/voice/` reusing Phase D `JarvisOrchestrator`, with PipeWire I/O (`pw-record`/`pw-play`), stdlib RMS VAD, push-to-talk fallback, wake-word adapters, local STT/TTS adapters (`faster-whisper`, `whisper.cpp`, `piper`, `kokoro`), optional `ElevenLabsTtsAdapter`, barge-in interruption, and clean shutdown. Real mic/STT/TTS hardware capture awaits approval to install optional engines and download models.
- **Architecture:** See [ARCHITECTURE.md](ARCHITECTURE.md) for the standalone J.A.R.V.I.S runtime design (separate from Antigravity, the development agent).
- **Not Modified:** No Hyprland config files, Caelestia config, Fish config, shell PATH, or startup entries have been modified.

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
