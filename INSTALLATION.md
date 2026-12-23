# Installation Guide (Phase A — Native Desktop Control)

All J.A.R.V.I.S tools are installed strictly inside `~/Documents/J.A.R.V.I.S` without global `pip`/`uv` installs, AUR packages, or changes to `~/.config/hypr`.

## 1. Hypruse Isolated Installation

Installed with `uv 0.14.0` using explicit directory overrides:

```bash
UV_TOOL_DIR=/home/archie-linux/Documents/J.A.R.V.I.S/tools \
UV_TOOL_BIN_DIR=/home/archie-linux/Documents/J.A.R.V.I.S/bin \
UV_CACHE_DIR=/home/archie-linux/Documents/J.A.R.V.I.S/cache \
uv tool install hypruse
```

### Exact Installed Paths

- **Executable symlink:** `/home/archie-linux/Documents/J.A.R.V.I.S/bin/hypruse`
  - Points to `/home/archie-linux/Documents/J.A.R.V.I.S/tools/hypruse/bin/hypruse`
- **Virtual environment & packages (29 packages, `hypruse 0.17.0`):**
  - `/home/archie-linux/Documents/J.A.R.V.I.S/tools/hypruse/`
- **`uv` tool metadata in `tools/`:**
  - `/home/archie-linux/Documents/J.A.R.V.I.S/tools/.gitignore`
  - `/home/archie-linux/Documents/J.A.R.V.I.S/tools/.lock`
- **Download cache:**
  - `/home/archie-linux/Documents/J.A.R.V.I.S/cache/`
- **Python interpreter (pre-existing, NOT installed by J.A.R.V.I.S):**
  - `/home/archie-linux/Documents/J.A.R.V.I.S/tools/hypruse/bin/python` symlinks to the pre-existing `uv`-managed interpreter `/home/archie-linux/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/bin/python3.12` (present on the system since August 24).
  - Do **not** delete that interpreter when uninstalling J.A.R.V.I.S.

### PATH Note

`/home/archie-linux/Documents/J.A.R.V.I.S/bin` has intentionally **not** been added to your shell `PATH`. Invoke Hypruse directly as:

```fish
~/Documents/J.A.R.V.I.S/bin/hypruse doctor
~/Documents/J.A.R.V.I.S/bin/hypruse desktop
```

## 2. Hyprland 0.57.2 & Lua Configuration Compatibility

Inspected directly in `hypruse 0.17.0` (`tools/hypruse/lib/python3.12/site-packages/hypruse/hyprctl.py`, `dialogs.py`, `background.py`, `server.py`) and verified against the live session:

- **Config manager detection:** `hyprctl.provider()` probes whether the running Hyprland session uses the legacy `hyprland.conf` manager or the Lua config manager (`~/.config/hypr/hyprland.lua`). In your live session, `hypruse doctor` reported:
  ```text
  [ok] session  instance 11cbc6c577b8..., 1 monitor(s), lua config
  ```
- **IPC differences handled natively:** Under Hyprland 0.56+ Lua config management, `hyprctl dispatch` evaluates arguments as Lua expressions and `hyprctl keyword` is refused. `hypruse 0.17.0` speaks the Lua IPC dialect automatically and includes specific fixes/comments targeting Hyprland `0.57.2`.
- **Window rule scoping:** `dialogs.py` supports dynamic Lua window rules (`hyprctl.eval_lua`) on Hyprland `0.57+`.
- **Known limitation with Lua keybinds:** `use_bind` cannot execute binds defined in a Lua Hyprland config (`Action lua`), because Hyprland exposes no supported IPC mechanism to invoke a Lua bind directly. Attempting `hypruse use_bind <COMBO>` on a Lua bind exits with status `1` and explains this limitation.
- **No config changes made:** `~/.config/hypr/hyprland.lua` and all other files under `~/.config/hypr/` were left untouched (read-only inspection only).

## 3. Diagnostics Executed

Command run against the live Wayland/Hyprland session:

```fish
~/Documents/J.A.R.V.I.S/bin/hypruse doctor
```

Summary of results after `wtype 0.4-2.2` installation (`11` passed, `0` failed, exit code `0`):

| Check | Status | Details |
| :--- | :--- | :--- |
| `dependencies` | ok | `grim`, `wtype` found |
| `session` | ok | Instance `11cbc6c577b8...`, 1 monitor, `lua config` |
| `events` | ok | Event socket reachable |
| `pointer` | ok | Virtual-pointer handshake ok |
| `screenshot` | ok | `grim` capture ok on `eDP-1` (630 bytes) |
| `window shots` | ok | `grim -T` window-self capture supported |
| `accessibility` | ok | Bus reachable; 5 apps expose a tree (Spotify and VS Code do not; see below) |
| `chromium` | ok | No Chromium-family browser detected (Helium is currently running) |
| `agent windows` | ok | `misc:focus_on_activate` is on; hypruse disables it per-window on agent workspaces |
| `mode` | ok | Screenshots: image mode |
| `skill` | ok | Optional agent skill not installed |

```text
All checks passed. hypruse is ready.
```

Also verified live: `~/Documents/J.A.R.V.I.S/bin/hypruse desktop` succeeded and reported monitor `eDP-1`, workspaces (`1`, `2`, `special:music`), open windows, cursor position, and Caelestia shell layer surfaces.

## 4. `wtype` System Dependency (Installed)

`wtype` was installed via pacman with user approval:

- **Package:** `wtype 0.4-2.2` (`cachyos-extra-v3`) at `/usr/bin/wtype`
- **Download size:** `10.43 KiB` (`23.92 KiB` installed)
- **Dependencies:** `libxkbcommon`, `wayland` (already present)
- **Uninstall note:** `wtype` is a system package and is **not** removed by `uninstall.fish`.

## 5. Optional Post-Phase-A Notes

- **Accessibility for Electron/Chromium apps (Spotify, VS Code, Helium):** If you later want `ui`/`click_ui` to work by element name instead of falling back to screenshots/vision, those apps need `--force-renderer-accessibility` plus `hypruse a11y on` and an app restart.
- **Emergency stop keybind (not configured yet):** When you are ready to modify `~/.config/hypr/hyprland.lua`, consider binding `hypruse stop` to a keyboard shortcut.

## 6. Persistent Memory & Action Audit Databases (Phase F2)

- **Memory database (default):** `~/Documents/J.A.R.V.I.S/config/memory.db` (configurable via `JARVIS_MEMORY_DB_PATH`, git-ignored).
- **Audit database (default):** `~/Documents/J.A.R.V.I.S/config/audit.db` (configurable via `JARVIS_AUDIT_DB_PATH`, git-ignored).
- Both use Python stdlib `sqlite3` with WAL mode, parameterized SQL, indexes, and zero extra dependencies. Neither requires API keys.
- `uninstall.fish` preserves `config/` so user memories and audit logs are never deleted unexpectedly.

## 7. Floating Orb & Full-Screen HUD (Phase F3 — Quickshell)

- **UI location:** `~/Documents/J.A.R.V.I.S/ui/quickshell/` (completely separate from `~/.config/quickshell/` and Caelestia).
- **IPC socket:** `$XDG_RUNTIME_DIR/jarvis-hud.sock` (fallback `config/jarvis-hud.sock`), owner-only mode `0600`, unlinked automatically on shutdown.
- **Launch manually (does not touch Hyprland or startup files):**
  ```fish
  fish ~/Documents/J.A.R.V.I.S/ui/quickshell/launch-hud.fish
  ```
- **Optional Hyprland integration (manual, user-controlled):** Add a keybind or `exec-once` line in your own `~/.config/hypr/hyprland.lua` only when you decide to autostart it.
- **Uninstall:** `ui/quickshell/` is project-owned and removable directly; `uninstall.fish` leaves user data in `config/` and system `quickshell` untouched.

## 8. NVIDIA Provider & Isolated Hybrid Voice Setup (Phase F4.1)

- **Voice virtual environment:** `~/Documents/J.A.R.V.I.S/tools/voice/` (uses pre-existing `uv`-managed Python `3.12.14`; `av==18.1.1` pinned `<19` for `faster-whisper 1.2.1` compatibility).
- **Local models (`models/`, git-ignored):**
  - `models/whisper/base.en/` (`141 MB`, CPU `int8`)
  - `models/piper/en_US-lessac-medium.onnx` + `.onnx.json` (`61 MB`, CPU ONNX)
  - `models/openwakeword/` (`hey_jarvis_v0.1.onnx`, `melspectrogram.onnx`, `embedding_model.onnx`, `3.6 MB`)
- **Configuring NVIDIA Nemotron (never paste API keys into chat or commit `.env`):**
  1. Copy `.env.example` to `.env` inside `~/Documents/J.A.R.V.I.S/`.
  2. Obtain an API key from NVIDIA Build and set `NVIDIA_API_KEY=...` in your local `.env`.
  3. Set `JARVIS_PROVIDER=nvidia` (default verified model: `nvidia/nemotron-3.5-lightning-30b-a3b`).
  4. To enable local voice with the HUD, also set:
     ```ini
     JARVIS_WAKE_ENGINE=openwakeword
     JARVIS_STT_ENGINE=faster_whisper
     JARVIS_TTS_ENGINE=piper
     ```
  5. Launch with `fish ~/Documents/J.A.R.V.I.S/ui/quickshell/launch-hud.fish` (automatically picks `tools/voice/bin/python`). The microphone stays **OFF** until you explicitly enable it in the HUD or pass `--enable-mic`.
- **Measured CPU/RAM footprint (no GPU VRAM used):** `~511.5 MB` RSS after loading Faster-Whisper `base.en` INT8; `~655.7 MB` RSS with both Whisper and openWakeWord loaded.

## 9. Uninstalling

See [uninstall.fish](uninstall.fish). Always preview first:

```fish
# Preview what will be removed (no changes made)
fish ~/Documents/J.A.R.V.I.S/uninstall.fish --dry-run

# Remove installed J.A.R.V.I.S isolated environment, symlink, and cache
fish ~/Documents/J.A.R.V.I.S/uninstall.fish

# Skip interactive confirmation prompt
fish ~/Documents/J.A.R.V.I.S/uninstall.fish --yes
```

`uninstall.fish` **never** uses `sudo`, never touches anything outside `~/Documents/J.A.R.V.I.S`, never uninstalls system packages (such as `wtype`, `grim`, `hyprland`, or `uv`), never removes `~/.local/share/uv/python`, and preserves user data directories (`config/`, `logs/`, `models/`, `src/`).
