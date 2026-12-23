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
│   └── desktop/           # Policy-gated Hypruse adapter & MCP config (Phase C)
├── tests/                 # Unit tests & disposable GTK 3 verification app
├── tools/                 # Isolated tool environments (tools/hypruse)
├── ARCHITECTURE.md        # Full standalone J.A.R.V.I.S runtime architecture
├── DEPENDENCIES.md        # System, project-local, and remaining dependencies
├── INSTALLATION.md        # Exact install steps, verification, and caveats
├── install-manifest.txt   # Record of installed project-owned & pre-existing items
├── README.md              # Project overview
└── uninstall.fish         # Safe project-scoped uninstaller (fish)
```

## Current Status (Phase C Complete)

- **Installed:** `hypruse 0.17.0` (isolated via `uv` into `tools/hypruse`, executable symlinked at `bin/hypruse`, cache in `cache/`). System package `wtype 0.4-2.2` installed separately by the user. No additional packages were added in Phase C (`src/desktop/` uses Python stdlib only).
- **Verified Working:**
  - `hypruse doctor` passed all 11 checks (`EXIT=0`).
  - Live non-disruptive desktop tests on disposable GTK 3 window (agent workspace 99): window observation, screenshot (`grim -T`), numbered `marks`, AT-SPI `ui`, button click, checkbox toggle, text set, `keyboard type`, `keyboard key ctrl+k`, background accessibility scroll, floating/resize/place/center/move/close IPC, `sequence --dry-run`, `pointer` dry-runs & background refusal guard, clipboard opt-in refusal guard, and native MCP stdio handshake (14 default tools).
  - Unit tests in `tests/test_desktop_layer.py` pass without a live desktop.
- **Desktop Control Layer:** Modular, policy-gated package in [src/desktop/](src/desktop/README.md) separating observation from actions and exposing Hypruse's native MCP stdio server descriptor.
- **Architecture:** See [ARCHITECTURE.md](ARCHITECTURE.md) for the standalone J.A.R.V.I.S runtime design (separate from Antigravity, the development agent).
- **Not Modified:** No Hyprland config files, shell PATH, or startup entries have been modified.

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
