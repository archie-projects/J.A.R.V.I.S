# J.A.R.V.I.S Desktop Control Layer (`src/desktop/`)

Modular Python adapter (standard library only — zero extra dependencies) that exposes **Hypruse `0.17.0`**'s real verified Wayland/Hyprland capabilities to the future standalone J.A.R.V.I.S voice assistant runtime.

> **Important separation:** Antigravity is the development agent used to build this repository. This package is part of the **standalone J.A.R.V.I.S runtime** that will operate the desktop from voice commands independently.

## Architecture

- [`models.py`](models.py) — Structured dataclasses and enums (`DesktopResult`, `HypruseExitCode`, `PermissionRequest`, `PolicyOutcome`, `PolicyDecision`, `ActionCategory`).
- [`policy.py`](policy.py) — `PermissionPolicy` separating ordinary actions from sensitive ones:
  - **Allowed without repeated confirmation:** Observation, launching ordinary apps, clicking, typing, scrolling, window/workspace management, non-destructive sequences.
  - **Requires explicit approval:** Closing non-agent user windows, purchases/payments, sending messages/emails, destructive actions (`rm -rf`, `delete permanently`, etc.), credential/auth prompts (`--allow-auth`), clipboard access, and system-wide changes (`pacman`, `systemctl`, `/etc`, `~/.config/hypr`).
  - **Denied outright:** Privilege-escalation launches (`sudo`, `doas`, `pkexec`, `su`, `run0`, `sudoedit`).
- [`hypruse_client.py`](hypruse_client.py) — Subprocess wrapper invoking `~/Documents/J.A.R.V.I.S/bin/hypruse <verb> ... --json` with `shell=False`, explicit argument lists, timeouts, JSON parsing, and preserved exit codes (`0` ok, `1` error, `2` usage, `3` refused, `4` no result). Never falls back to arbitrary shell commands.
- [`observer.py`](observer.py) — Strictly **read-only** interface (`doctor`, `desktop`, `screenshot`, `zoom`, `ui`, `marks`, `binds`, `wait_for`).
- [`actions.py`](actions.py) — **Policy-gated** mutating interface (`launch`, `click_ui`, `pointer_*`, `keyboard_*`, `hypr_*`, `use_bind`, `sequence`, `clipboard_*`).
- [`mcp_config.py`](mcp_config.py) — Descriptor and handshake probe for Hypruse's native MCP stdio server (`bin/hypruse serve`, 14 default tools; `clipboard` is opt-in via `HYPRUSE_CLIPBOARD=1`).

## CLI Adapter vs Native MCP Server

Hypruse `0.17.0` already ships a native MCP stdio server (`~/Documents/J.A.R.V.I.S/bin/hypruse serve`) exposing 14 tools by default (`desktop`, `screenshot`, `zoom`, `ui`, `marks`, `binds`, `wait_for`, `pointer`, `keyboard`, `click_ui`, `hypr`, `launch`, `use_bind`, `sequence`).

- **MCP-native orchestrators** can connect directly using `mcp_server_config()` (no reinvented desktop IPC).
- **Direct Python callers** can use `DesktopObserver` + `DesktopActions` to get J.A.R.V.I.S's `PermissionPolicy` layer automatically around every call.
- **Safety note:** When connecting directly to Hypruse's MCP server in Phase D+, wrap mutating MCP tool calls with `PermissionPolicy` at the J.A.R.V.I.S tool-router boundary so the same policy applies consistently.

## Known Hyprland `0.57.2` / Hypruse Limitations

- **`use_bind`:** All 151 binds in your current Lua Hyprland config are `action: "lua"`. Hyprland exposes no IPC API to execute Lua binds, so `use_bind` returns exit `1`. Use `hypr_*` and `launch` directly instead.
- **Clipboard:** Disabled by default (`exit 3`) unless `HYPRUSE_CLIPBOARD=1` is explicitly set AND `PermissionPolicy` approves.
- **Background pointer:** Moving or clicking the real cursor is refused (`exit 3`) in background mode; use `click_ui` or `pointer_scroll(window=...)` for background windows.
- **Off-screen `zoom --shot`:** Refused (`exit 3`) for windows on non-visible workspaces to prevent clicking the wrong window.
- **`marks --out`:** Outputs JPEG — pass a `.jpg`/`.jpeg` filename.
- **Browser DOM:** Hypruse has no built-in CDP/Playwright API; browsers are driven as ordinary Wayland windows (AT-SPI when enabled, or screenshot/zoom/pointer).
