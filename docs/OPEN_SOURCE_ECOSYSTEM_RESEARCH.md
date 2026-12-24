# J.A.R.V.I.S. — Open-Source Ecosystem Research & General-Agent Architecture Proposal

> **Date:** 2026-12-25  
> **Scope:** Research-only architectural review before further feature implementation. No Phase G2 code or desktop-control replacements have been implemented yet.  
> **Baseline:** Commit `79d43bd` (`main`, synced with `origin/main`).  
> **Target Environment:** CachyOS Linux, Hyprland `0.57.2` (Lua config manager), Caelestia shell, Quickshell `0.3.2`, PipeWire `1.6.12`, Intel 210H, NVIDIA RTX 5050 (`8 GB` VRAM), `16 GB` RAM, system Python `3.14` + isolated `uv` Python `3.12` (`tools/voice/`).

---

## 1. Executive Summary

J.A.R.V.I.S. should pivot from building individual app/task handlers toward a **general-purpose, MCP-first Linux AI agent core** that preserves our verified voice, HUD, memory, audit, and safety foundation while delegating specialized capabilities to proven open-source projects.

Key findings from direct GitHub metadata, `Cargo.toml`/`pyproject.toml`, `CHANGELOG.md`, and README/source inspection:

1. **Do NOT replace our entire project with an all-in-one desktop assistant monolith.**
   - `Robee99/PersonalJarvis` has rebranded to **`Dodaios/Dodaios`** (`v7.3.1`, Apache-2.0, 500 stars). It is primarily an Electron/Python **Agentic IDE** for managing 10 coding CLIs (Claude Code, Codex, Cursor CLI, etc.) and defaults new chats to *Bypass permissions*.
   - `0C4rn4g3/jarvis-assistant` (0 stars, MIT, single commit `2026-10-31`) is tightly coupled to Google Gemini Live for voice, PySide6/XWayland, and `wdotool`/`ydotool` — less robust than our verified Pipecat + local wake/STT/TTS + Hyprland-native stack.
   - `HKUDS/nanobot` (`v0.5.1`, MIT, 51k stars) and `openclaw/openclaw` (MIT, 396k stars, TypeScript) are strong personal gateways, **not** Hyprland-native voice HUDs. Their *patterns* (MCP presets, Markdown skills, document/web extraction, scheduled tasks) are worth borrowing, not replacing our runtime.

2. **The biggest missing primitive in our current codebase is a universal MCP Client Hub.**
   - Today, `ToolRegistry` ([`src/runtime/tools.py`](../src/runtime/tools.py)) only accepts hardcoded Python handlers registered at startup.
   - Adding the official **`modelcontextprotocol/python-sdk`** (`mcp`, MIT, 25k stars) — wrapped centrally by `ToolDispatcher`, `PermissionPolicy`, approvals, and `AuditStore` — immediately unlocks mature browser, filesystem, Git, desktop, search, and third-party ecosystems without writing one handler per website or app.

3. **Linux / Hyprland computer-use verdict (`hypruse` vs `computer-use-linux` vs `hyprhands` vs `computer-use-wayland`):**
   - **Retain `IlyasKhallouki/hypruse` (`v0.17.0`, MIT)** as our primary Hyprland `0.57.2`-native backend right now (already installed & verified; zero `/dev/uinput`, zero root, zero compositor plugins, zero portals; native `zwlr_virtual_pointer_v1`, `sendshortcut`, and Lua-config agent workspaces).
   - **Evaluate & optionally integrate `agent-sh/computer-use-linux` (`v0.7.75`, MIT, 1,143 stars, Rust)** as a pluggable MCP server in a side-by-side Hyprland test — it offers major advantages `hypruse` lacks (low-token searchable AT-SPI snapshots reducing tool payloads ~10x, `snapshot_id` staleness guards, `typing` address-bar protection, `run_batch`, terminal remote control for kitty/wezterm/tmux/screen, DevTools CDP background tab delivery, and `computer-use-linux-indicator`). *Caveat:* its pointer backend on Wayland relies on `/dev/uinput` (`ydotool`) or `org.freedesktop.portal.RemoteDesktop` rather than `zwlr_virtual_pointer_v1`.
   - **Reject `phamTuan207/computer-use-wayland`** (builds and injects a **Hyprland `0.57.2`-ABI-pinned compositor plugin** and modifies `~/.config/hypr/hyprland.lua` + requires logout/login — violates our desktop hygiene rules and breaks on compositor upgrades).
   - **Reject `berker-z/hyprhands`** (1 star, stale since `2026-09-27`, `v0.1`, tests parsing only) and **`MasonRhodesDev/hyprhands`** (0 stars, Phase 1 only, single commit `2026-09-29`, no AT-SPI yet).

4. **Browser automation verdict:**
   - Stop trying to drive web pages through blind keyboard shortcuts (`ctrl+t`, typing URLs).
   - Integrate **`microsoft/playwright-mcp`** (Apache-2.0, 41k stars) as our structured DOM/accessibility-snapshot MCP server for arbitrary web browsing, searching, reading, and multi-step workflows.
   - Optionally evaluate **`ChromeDevTools/chrome-devtools-mcp`** (BSD-3-Clause, 64k stars) for attaching to live Chromium/Chrome debugging sessions, and **`browser-use/browser-use`** (MIT, 124k stars, Python) as an optional delegated web sub-agent (note: pin exact versions and configure your own LLM/local browser rather than Browser Use Cloud).

5. **Preserve our core investments:**
   - Keep **Pipecat `1.15.0`** + **OpenWakeWord** (`hey_jarvis`) + **Moonshine STT** + **Kokoro TTS** + **NVIDIA Nemotron** + **PipeWire** transport (verified live!).
   - Keep **Quickshell `0.3.2` 3D energy orb & HUD** + owner-locked Unix socket IPC.
   - Keep **`PermissionPolicy`**, **`AuditStore`** (append-only SQLite + secret redaction), **`MemoryStore`** (SQLite with secret rejection), and **`AppRegistry`** (`src/apps/`).
   - **Borrow one critical UX architecture idea from `avifenesh/softfall` (MIT, built on `computer-use-linux`) and `Dodaios`:** split the **fast conversational voice loop** from a **background task runner / specialist agents** so long multi-step computer/browser/coding workflows execute reliably with observe → verify → replan while voice stays responsive and interruptible.

---

## 2. What J.A.R.V.I.S. Already Has (Baseline Audit)

| Layer | Current Code | Strengths | Gaps for General-Purpose Agency |
| :--- | :--- | :--- | :--- |
| **Voice I/O** | `src/voice/` (`pipecat_runtime.py`, `pipewire_transport.py`, `wake_listener.py`, `models/`) | Verified live E2E: local `OpenWakeWord` → `Moonshine` (CPU, `138 MB`) → `NvidiaLLMService` (Nemotron 30B, ~540–715 ms TTFT) → `Kokoro` (CPU, `338 MB`, RTF `0.27`). Single-mic ownership, raw PCM, clean shutdown. | Voice pipeline calls `ToolDispatcher` directly inside a single LLM turn; no background task delegation or async progress narration for long multi-step plans. |
| **HUD / UI** | `ui/quickshell/` + `src/ui/` | Frosted glass Quickshell HUD, live 3D orb, approval cards, memory/audit panels, single-instance `fcntl.flock` Unix socket. | Needs task-plan/step-progress view and MCP server/plugin status display. |
| **Brain / Providers** | `src/brain/` (`openai_compat.py`, `anthropic_provider.py`, `local_provider.py`, `router.py`, `presets.py`) | Provider-independent, retries/backoff, NVIDIA Nemotron + OpenRouter presets, local Ollama/llama.cpp fallback ready. | `JarvisOrchestrator` is a simple 8-step tool loop (`handle_user_message`) without explicit task state, plan/verify/replan, context compaction, or sub-agent delegation. Also text/HUD uses `JarvisOrchestrator` while voice uses Pipecat's separate LLM loop. |
| **Desktop Control** | `src/desktop/` + `tools/hypruse` (`0.17.0`) | Clean separation (`DesktopObserver` vs `DesktopActions`), `PermissionPolicy`, native Hyprland `0.57.2` Lua support, no plugins/root/ydotool, `bin/hypruse serve` MCP server available. | Currently invoked via CLI subprocess wrapper rather than persistent MCP session; missing token-saving AT-SPI tree search and DevTools/terminal channels. |
| **App Discovery** | `src/apps/` (G1) | Discovers 204 XDG `.desktop` apps (77 visible/available), resolves Helium cleanly, verifies actual window & workspace via `DesktopObserver`. | Works well for launching; keep as a lightweight tool alongside desktop/MCP. |
| **Memory & Audit** | `src/memory/`, `src/audit/` | Local SQLite, secret rejection/redaction, append-only audit log, explicit writes. | Lacks semantic/embedding recall, conversation history search, and structured task-execution history/undo log. |
| **Safety / Policy** | `src/desktop/policy.py`, `src/runtime/dispatcher.py` | Central allow/approval/deny enforcement, privilege-escalation denial, timeout guards, audit logging. | Needs uniform policy wrapper for **external MCP tools**, **sandboxed shell/code execution**, **filesystem allow-lists**, and prompt-injection tagging for untrusted web/screen outputs. |
| **Missing Domains** | *(None yet)* | — | **MCP Client Hub**, **Browser DOM automation**, **Filesystem & document reader**, **Sandboxed code/shell execution**, **Web search/fetch**, **Background planner/sub-agents**, **Skills/plugin loader**. |

---

## 3. Detailed Evaluation of Named Repositories

All data below was fetched directly from GitHub (`api.github.com` and `raw.githubusercontent.com`) on `2026-12-24`/`2026-12-25`.

### 3.1 `Robee99/PersonalJarvis` → **`Dodaios/Dodaios`**

- **Status:** `Robee99/PersonalJarvis` (6 stars, last push `2026-12-18`, Apache-2.0, Python) officially rebranded to **`Dodaios/Dodaios`** (500 stars, 215 forks, 125 open issues, Apache-2.0, Python, `v7.3.1` released `2026-12-21`, pushed `2026-12-24`).
- **What actually works:** Local-first desktop app + Agentic IDE orchestrating **10 coding CLIs** (Claude Code, Codex, Cursor CLI, OpenCode, Kimi Code, GLM, Grok Build, Antigravity, DeepSeek Harness, Devin), 11 LLM providers (including NVIDIA NIM, OpenRouter, Ollama), parallel Git-worktree coding threads, Team Threads with cross-model review, diff verification, voice dictation (NVIDIA Parakeet), mobile companion, MCP server config (`mcp.json`).
- **Maintained?** Yes — very active (`v7.3.1`, daily PRs).
- **Arch / CachyOS & Hyprland compatibility:** Linux glibc supported (`AppImage` / `uv`), **but** README explicitly notes *"macOS and Linux receive less automated testing than Windows 11"*. No Hyprland-native control layer.
- **Model / paid service requirements:** Bring-your-own API keys, existing coding CLI subscriptions, or local Ollama. No account required (optional Google/Slack/Figma OAuth uses project token service).
- **Integration with our Python architecture:** Heavy monolith (`pyproject.toml` is `65 KB`!), brings its own desktop UI, Electron/web stack, IDE board backend, Unreal/3D campus assets. Would duplicate/conflict with our Quickshell HUD, Pipecat voice pipeline, and safety layer.
- **Security caveat:** README states *"New chats start in Bypass permissions, where nothing pauses unless a hard block triggers."* That is weaker than our default policy.
- **Verdict:** **DO NOT ADOPT as base.** **Borrow patterns:** repo-grounded coding-CLI delegation (calling `claude`/`codex`/`opencode` cleanly as specialist sub-agents), `mcp.json` user config schema, and diff-check verification for coding tasks.

### 3.2 `agent-sh/computer-use-linux`

- **URL:** `https://github.com/agent-sh/computer-use-linux` (`v0.7.75`, pushed `2026-12-24`)
- **Metrics:** **1,143 stars**, 129 forks, **0 open issues**, **MIT**, **Rust** (MSRV 1.95; prebuilt `x86_64`/`aarch64` glibc 2.28+ binaries on GitHub Releases & npm `@avifen/computer-use-linux`).
- **What actually works:**
  - Production-grade MCP server + CLI + HTTP transport (`rmcp 3.5.1`).
  - **Semantic AT-SPI trees** (with P2P disabled to avoid AppArmor hangs!) with **token-saving search/paging**: `max_tree_bytes: 0`, `interactive_only: true`, `get_tree_page(query, role, within)`, spill files (`0600`). README benchmark: ~41 KB vs ~404 KB (~10× token savings) on an eBay search sequence!
  - **`snapshot_id` staleness checks** preventing acting on replaced accessibility trees.
  - **`typing` safety guard** (`v0.7.74`): separates browser address bar from page fields so agents don't accidentally type search text into URL bars.
  - **Single-round-trip post-action verification**: `screenshot_after`, `include_tree`, `tree_detail` on every mutating tool.
  - **`run_batch`** (1–100 desktop steps passing latest `snapshot_id` along).
  - **Background input routes**: AT-SPI EditableText/actions, DevTools CDP tab delivery, terminal channels (`kitty` remote socket, `wezterm`, `tmux`, `screen`), Hyprland `sendkeystate`.
  - **Focus re-check right before input (`v0.7.75`)** — refuses with `"Nothing was sent"` if a dialog stole focus mid-action.
  - **On-screen click-through overlay** (`computer-use-linux-indicator`, `smithay-client-toolkit` + `wlr-layer-shell`, automatically hidden during screenshots).
  - **`run_shell` disabled by default** (`COMPUTER_USE_LINUX_ENABLE_SHELL=1` opt-in).
- **Maintained?** Extremely active — daily releases (`v0.7.73` → `v0.7.74` → `v0.7.75` within 4 days).
- **Arch / CachyOS & Hyprland compatibility:** Explicit Hyprland window backend (`hyprctl`), `grim` screenshots, `wtype` text entry, `sendkeystate` background keys, `wlr-layer-shell` overlay. **Important caveat:** its README states Wayland pointer actions use **`/dev/uinput` (`ydotool`) or `org.freedesktop.portal.RemoteDesktop`** (not `zwlr_virtual_pointer_v1` directly). Its sibling voice orb (`softfall`) notes right-click/double-click/drag were not yet tested on Hyprland.
- **Model / paid service requirements:** None (pure MCP server/CLI).
- **Integration with our Python architecture:** **Trivial** via our new MCP Client Hub (`stdio`), zero Rust compilation if using the pinned GitHub Release binary inside `tools/`.
- **Duplicates what we have?** Overlaps with `IlyasKhallouki/hypruse` (`v0.17.0`).
- **Verdict:** **HIGH-VALUE CANDIDATE — Benchmark side-by-side against `hypruse` on our Hyprland `0.57.2` machine via MCP before deciding.** Best candidate if we want cross-compositor support, 10× smaller AT-SPI token usage, `typing` address-bar safety, `run_batch`, and kitty/tmux remote input — *provided* its pointer backend behaves cleanly without needing privileged `ydotoold` changes.

### 3.3 `berker-z/hyprhands`

- **URL:** `https://github.com/berker-z/hyprhands` (`v0.1`, pushed `2026-09-27`)
- **Metrics:** 1 star, 0 forks, 0 open issues, **MIT**, **Rust** (tiny `Cargo.toml`: `serde`, `serde_json`, `base64`, `zbus`).
- **What actually works:** Hyprland IPC (`hyprctl -j`, `socket2`), `grim`, `wtype`/`wlrctl`/`ydotool` (drag needs `ydotool`), AT-SPI over D-Bus, **interesting ideas:** versioned per-app memory (`app_notes` with staleness checks), `cli_help` (`--help`/man probes), `dbus_inspect`/`dbus_call` (MPRIS Spotify, `org.gtk.Actions`).
- **Maintained?** Low activity — single developer, last commit `2026-09-27`, no releases, README states *"tests: parsing logic only"*, *"multi-monitor, fractional scaling: untested"*.
- **Verdict:** **DO NOT ADOPT as desktop backend** (superseded by both `hypruse` and `computer-use-linux`). **Borrow 2 clever ideas:** D-Bus app control (MPRIS, `org.gtk.Actions`) and versioned per-app notes/memory.

### 3.4 `MasonRhodesDev/hyprhands` *(disambiguation)*

- **URL:** `https://github.com/MasonRhodesDev/hyprhands` (same repo name; searched because of `hyprhands` ambiguity)
- **Metrics:** 0 stars, 0 forks, 16 open issues, **MIT**, **Rust**, single commit `2026-09-29` (`pushed_at: 2026-12-24`).
- **What actually works:** Phase 1 only (IPC, capture, input, owner takeover detection via cursor drift / monitor focus / stop file). Accessibility tree and screen text not implemented yet. Literally credits `hypruse` in `NOTICE.md`.
- **Verdict:** **DO NOT ADOPT** (early Phase 1 prototype; borrow only its simple owner-takeover check pattern if needed).

### 3.5 `0C4rn4g3/jarvis-assistant`

- **URL:** `https://github.com/0C4rn4g3/jarvis-assistant` (pushed `2026-10-31`)
- **Metrics:** 0 stars, 0 forks, 0 open issues, **MIT**, **Python** (flat single-folder layout of ~50 scripts; `requirements.txt` uses `google-genai`, `mcp`, `PySide6-Essentials`, `ddgs`, `pypdf`, `sounddevice`, `mss`, `pynput`, `pywinctl`, `keyring`, `composio`).
- **What actually works:** Voice assistant tied directly to **Google Gemini Live** (`gemini-3.8-live`) for voice, PySide6/QML UI, MCP plugin client, AT-SPI helper, Composio account integrations, undo log, scheduled tasks.
- **Maintained?** No clear ongoing maintenance (single-day repo snapshot `2026-10-31`, 0 stars, 0 forks, no releases).
- **Arch / CachyOS & Hyprland compatibility:** Linux requires `wdotool`/`ydotool`, `python-gobject`, `at-spi2-core`, and **XWayland** for notch positioning; screenshots fall back to `grim`.
- **Model / paid service requirements:** Voice requires `GEMINI_API_KEY` (Google AI Studio). Accounts rely on Composio. Optional Antigravity OAuth plugin warns Google may suspend accounts.
- **Verdict:** **DO NOT ADOPT.** Inferior to our modular Pipecat + NVIDIA + local speech + Quickshell + Hyprland-native architecture, unmaintained, and relies on XWayland/Gemini-only voice. **Minor idea worth borrowing:** reversible file-trash/undo tracking (`"undo that"`).

### 3.6 `phamTuan207/computer-use-wayland`

- **URL:** `https://github.com/phamTuan207/computer-use-wayland` (pushed `2026-12-22`)
- **Metrics:** 2 stars, 0 forks, 912 open issues, **MIT**, **Python** + C Wayland protocol + **Hyprland compositor plugin** + Node CDP (`scripts/cdp.mjs`).
- **What actually works:** Virtual pointer/keyboard, fenced screenshots, AT-SPI, Chromium CDP (`browser observe/act` with `--after-scope` and `--no-after` assertions), vendored CLI-Anything harnesses, MCP bridge (`scripts/mcp_bridge.py`).
- **Major dealbreaker for our setup:**
  - Builds and loads a **Hyprland `0.57.2`-ABI-pinned compositor plugin** (refuses if Hyprland updates past `0.57.2`, requires `hyprland` dev headers, `wayland-protocols` staging XML, and **modifying `~/.config/hypr/hyprland.lua` + fresh login**).
  - Pulls in a pinned `Hyprglass` liquid-glass compositor plugin and custom cursor lease.
  - Explicitly forbids running alongside unexpected plugins; foreground-only desktop ownership (one session per user).
- **Verdict:** **DO NOT ADOPT.** Too invasive, violates our non-modification of Hyprland config rule, and will break on CachyOS rolling Hyprland updates. **Interesting ideas worth noting:** DOM `--scope` snapshots, `assert` verification before skipping post-action screenshots, and leveraging app-native CLIs (`--json`) when available.

---

## 4. Broader Open-Source Ecosystem Candidates

| Project | Stars | License | Lang | Pushed | Role / Key Strength | Fit for J.A.R.V.I.S. |
| :--- | ---: | :--- | :--- | :--- | :--- | :--- |
| **`IlyasKhallouki/hypruse`** | 97 | MIT | Python | `2026-12-24` | Hyprland-native MCP server (`0.57.2` Lua, `zwlr_virtual_pointer_v1`, `sendshortcut`, agent workspaces, zero root/plugin/ydotool). | **KEEP (already installed at `v0.17.0`).** Upgrade/connect via MCP client. |
| **`agent-sh/agent-workspace-linux`** | 258 | MIT | Rust | `2026-12-24` | Hidden, isolated Linux desktop + browser over MCP (X11/i3/KWin/GNOME/Hyprland/COSMIC). Agent never touches user mouse/focus. | **Optional future add-on** for unattended/background GUI tasks. |
| **`avifenesh/softfall`** | *(see GitHub)* | MIT | Rust/Py | Active | Voice orb built on `computer-use-linux` (Arch `.pkg.tar.zst`!). Fast-start streaming execution, speaker verification, safe-word approvals, `"watch until..."` polling. | **Study UX patterns** (early execution, takeover pause, safe-word confirmations, window watchers). Don't replace our Quickshell HUD. |
| **`modelcontextprotocol/python-sdk`** | 25,241 | MIT | Python | `2026-12-23` | Official Python MCP client & server SDK (`stdio`, Streamable HTTP). | **ADOPT (Core).** Powers our universal MCP Client Hub. |
| **`PrefectHQ/fastmcp`** | 29,109 | Apache-2.0 | Python | `2026-12-24` | Ergonomic Pythonic MCP server/client framework. | Optional wrapper if we expose J.A.R.V.I.S. itself or build custom Python MCP servers. |
| **`modelcontextprotocol/servers`** | 93,148 | Mixed* | TS/Py | `2026-12-21` | Reference MCP servers (`filesystem`, `git`, `fetch`, `memory`, etc.). | **ADOPT selectively** (e.g. `filesystem` scoped to approved dirs, `fetch` for public pages). |
| **`microsoft/playwright-mcp`** | 41,421 | Apache-2.0 | TS | `2026-12-23` | Official Playwright MCP server — structured accessibility snapshots of live web pages, deterministic refs, no vision model required. | **ADOPT (Browser).** Primary general browser automation tool via MCP. |
| **`ChromeDevTools/chrome-devtools-mcp`** | 64,557 | BSD-3-Clause | TS | `2026-12-24` | Live Chrome/Chromium DevTools MCP (console, network, Puppeteer automation). Officially Chrome/CfT only (other Chromium forks best-effort). | **Optional secondary** if attaching to a real Chromium debugging session. |
| **`browser-use/browser-use`** | 124,276 | MIT | Python | `2026-12-21` | Autonomous browser agent (`v1.0.12`, persistent Python REPL + CDP on Pydantic AI). | **Optional specialist sub-agent** for hard multi-page web tasks (pin exact version; avoid mandatory Cloud key). |
| **`pydantic/pydantic-ai`** | 21,915 | MIT | Python | `2026-12-24` | Typed Python agent framework: native MCP client, structured outputs, tool loops, multi-provider (OpenAI, Anthropic, Gemini, NVIDIA/compat, Ollama). | **Top candidate** if we outgrow our custom `JarvisOrchestrator` loop; evaluate carefully before replacing `src/brain/`. |
| **`huggingface/smolagents`** | 30,963 | Apache-2.0 | Python | `2026-12-24` | Lightweight code-thinking agent library (`CodeAgent`). | Useful reference for sandboxed code-execution planning; heavier than needed right now. |
| **`openai/openai-agents-python`** | 31,533 | MIT | Python | `2026-12-24` | Multi-agent handoffs, guardrails, tracing, MCP. | Alternative to `pydantic-ai`, slightly more OpenAI-convention biased. |
| **`langchain-ai/langgraph`** | 46,749 | MIT | Python | `2026-12-22` | Stateful graph orchestration & checkpointing. | Too heavyweight for our clean single-user desktop runtime today. |
| **`aaif-goose/goose`** | 58,172 | Apache-2.0 | Rust | `2026-12-24` | Mature extensible local AI agent (MCP-native, executes/edits/tests code with any LLM). | **Optional delegated coding agent** (can be called via subprocess/ACP rather than embedded). |
| **`OpenHands/OpenHands`** | 96,283 | MIT | TS/Py | `2026-12-24` | Full software-engineering agent platform. | Too heavy for desktop runtime; overkill vs CLI coding agents. |
| **`openclaw/openclaw`** | 396,742 | MIT | TS | `2026-12-24` | Massive multi-OS/multi-channel personal agent ecosystem. | Wrong runtime language/UI stack for our Python/Quickshell/Hyprland core; monitor for MCP plugins/skills. |
| **`HKUDS/nanobot`** | 50,976 | MIT | Python | `2026-12-24` | Lightweight Python personal agent (`v0.5.1`): MCP presets, cron/triggers, `ddgs`, `readability-lxml`, `pypdf`/`python-docx`/`openpyxl`/`python-pptx`, ACP. | **Borrow dependency choices & patterns** (doc readers, web readability, MCP presets, skills, Dream memory). |
| **`trycua/cua`** | 37,013 | MIT | Rust | `2026-12-24` | Cross-OS computer-use drivers & VM sandboxes. | Primarily VM/sandbox-oriented; heavier than needed on native Hyprland. |
| **`bytedance/UI-TARS-desktop`** | 39,603 | Apache-2.0 | TS | `2026-10-09` | Multimodal GUI vision agent stack (oriented toward UI-TARS VL models). | Worth checking only if we later add a dedicated local GUI vision model (`8 GB` VRAM constrains this). |
| **`mem0ai/mem0`** | 70,932 | Apache-2.0 | Python | `2026-12-16` | Drop-in agent memory layer (embeddings/graph/fact extraction). | **Optional later upgrade** over our SQLite `MemoryStore` once we want semantic retrieval. |
| **`amontlabs/lcu`** | 2,655 | MIT | JS | `2026-12-23` | Decoupled Codex computer-use harness. | Node/Codex-specific; `computer-use-linux` / `hypruse` fit Linux Hyprland better. |
| **`Resource-Hacker/obsidience`** | 21 | Apache-2.0 | Python | `2026-12-22` | Early graph-native Linux desktop shell with voice-driven Executive Agent. | Too early (21 stars), interesting architecture to watch. |

*\*Check individual server licenses inside `modelcontextprotocol/servers` before vendoring.*

---

## 5. Side-by-Side: Linux Desktop Control Backends

| Feature | `IlyasKhallouki/hypruse` `0.17.0` *(current)* | `agent-sh/computer-use-linux` `0.7.75` | `berker-z/hyprhands` `0.1` | `phamTuan207/computer-use-wayland` |
| :--- | :--- | :--- | :--- | :--- |
| **Maintenance** | Active (`2026-12-24`, 97★, 1 issue) | Very active (`2026-12-24`, 1,143★, 0 issues) | Stale (`2026-09-27`, 1★) | Active (`2026-12-22`, 2★, 912 issues) |
| **License / Lang** | MIT / Python | MIT / Rust (prebuilt binary) | MIT / Rust | MIT / Python + C + Node |
| **Hyprland `0.57.2` Lua** | **Yes (native, verified)** | Yes (`hyprctl` window backend) | Likely (`hyprctl -j`) | Yes, **plugin ABI-pinned to `0.57.2`** |
| **Modifies Hyprland config?** | **No** | **No** | No | **Yes (`hyprland.lua` + login)** |
| **Root / `ydotool` / portals?** | **None required** | Wayland pointer uses `/dev/uinput` or portal | `drag` needs `ydotool` | Custom Wayland plugin + protocols |
| **Pointer protocol** | `zwlr_virtual_pointer_v1` | `/dev/uinput` or RemoteDesktop portal | `wlrctl` / `ydotool` | Custom protocol |
| **Background mode** | Agent workspaces `99..90` + `sendshortcut` + AT-SPI | AT-SPI + CDP + terminal sockets + `sendkeystate` | `key` addressed to window | Foreground-only session lease |
| **AT-SPI token efficiency** | Good (`ui`, `marks`, `offset`) | **Best-in-class (`query`, `role`, `within`, `max_tree_bytes: 0`, ~10× smaller)** | Basic `ui_tree` | Basic AT-SPI |
| **Staleness / focus guards** | Seat focus check (fixed #18) | **`snapshot_id` + pre-input focus re-check + `typing` URL-bar guard** | Post-move geometry readback | Snapshot freshness checks |
| **Batching / post-action obs** | `sequence` | **`run_batch` + `screenshot_after` + `include_tree`** | None | Action batches + `--no-after` asserts |
| **Extra unique features** | `zoom`, `marks`, zero setup | **Terminal remote (kitty/tmux/wezterm), CDP tab input, click-through indicator** | D-Bus MPRIS, versioned `app_notes`, `cli_help` | Vendored CLI-Anything, CDP `--scope` |
| **Recommendation** | **Keep as primary on Hyprland today** | **Test via MCP side-by-side; adopt if pointer works cleanly without privileged `ydotool`** | Skip (borrow D-Bus/notes ideas) | **Skip (too invasive/fragile)** |

---

## 6. Reuse vs. Replace vs. Retain Matrix

| Component | Decision | Rationale |
| :--- | :--- | :--- |
| **Voice pipeline** (`Pipecat 1.15.0`, `OpenWakeWord`, `Moonshine`, `Kokoro`, `PipeWire`) | **RETAIN** | Verified working live E2E; low VRAM (`0 MB` local speech); single-mic lifecycle hardened. |
| **Quickshell HUD & 3D Orb** (`ui/quickshell/`, `src/ui/`) | **RETAIN** | Custom-designed to your aesthetic, Wayland-native, low overhead, owner-locked IPC. |
| **LLM Providers & Router** (`src/brain/`) | **RETAIN + EXTEND** | Cloud-first NVIDIA Nemotron + OpenRouter + local fallback works cleanly. Add streaming/vision image blocks when needed. |
| **Safety Policy & Audit** (`src/desktop/policy.py`, `src/audit/`) | **RETAIN + GENERALIZE** | Upgrade `PermissionPolicy` into a **unified `SecurityPolicy`** covering MCP tools, shell/code execution, filesystem paths, browser actions, and prompt-injection framing. |
| **Persistent Memory** (`src/memory/`) | **RETAIN** *(upgrade later)* | Lightweight SQLite with secret rejection works. Add FTS5/BM25 or optional `mem0` embeddings later if recall falls short. |
| **App Registry** (`src/apps/`) | **RETAIN** | Small, clean, verified live with Helium (`204` entries), zero dependencies. |
| **Desktop Control** (`tools/hypruse` `0.17.0`) | **RETAIN + BENCHMARK `computer-use-linux`** | Keep `hypruse` as primary Hyprland backend; attach it via MCP client (persistent session instead of cold subprocess per call) and benchmark `agent-sh/computer-use-linux` side-by-side. |
| **Tool Registry** (`src/runtime/tools.py`) | **EXTEND with `mcp` SDK** | Add a **universal `McpClientHub`** (`modelcontextprotocol/python-sdk`, MIT) exposing arbitrary stdio/HTTP MCP servers through `ToolDispatcher` + `SecurityPolicy` + `AuditStore`. |
| **Browser Automation** | **REUSE (`microsoft/playwright-mcp`)** | Never hardcode YouTube/site workflows. Run `playwright-mcp` (Apache-2.0) over MCP for arbitrary web navigation, DOM inspection, search, reading, and form workflows. Optionally add `browser-use` later as a specialist sub-agent. |
| **Web Search & Page Reader** | **REUSE (`ddgs` + `readability-lxml` or `fetch` MCP)** | Lightweight non-GUI research without hijacking the user's browser window. |
| **Files & Documents** | **REUSE (`@modelcontextprotocol/server-filesystem` + `pypdf`/`python-docx`/`openpyxl`)** | General read/search/edit across user-approved directories with policy gating on writes/deletes. |
| **Code Execution & Shell** | **CUSTOM THIN GUARD + OPTIONAL CLI DELEGATION** | Scoped, approval-gated shell/Python runner (no silent root/sudo, working-dir limits, timeout, output truncation). For large coding tasks, optionally delegate to installed coding CLIs (`claude`, `codex`, `opencode`, `goose`). |
| **Agent Loop / Planner** | **UPGRADE `JarvisOrchestrator` (or evaluate `pydantic-ai`)** | Add explicit **Plan → Act → Observe → Verify → Replan** loop, persistent task state, honest failure/partial-success enforcement, context compaction, and **async background task execution** (so voice doesn't block!). |
| **Plugin / Skill System** | **BORROW (`SKILL.md` + `mcp.json`)** | Follow the converging industry standard (`hypruse`, `computer-use-linux`, `nanobot`, `Dodaios`): declarative `config/mcp.json` + Markdown skills loaded on demand, zero hardcoded intent routers. |

---

## 7. Proposed Target Architecture: General-Purpose MCP-First Agent Core

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                         USER INTERACTION SURFACES                          │
│   Voice (Pipecat 1.15.0 + OpenWakeWord + Moonshine + Kokoro)  │  Quickshell│
│   CLI (`src/interfaces/cli.py`)  │  Future phone/triggers     │  Orb & HUD │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ Fast conversational path (<=1s)
                                │ OR async delegated task (progress events)
┌───────────────────────────────▼────────────────────────────────────────────┐
│                      CENTRAL AGENT CORE (`src/agent/`)                     │
│  • Conversation & Task State Manager (multi-step, resumable, cancellable)  │
│  • Planner / Executor / Verifier Loop (Plan -> Act -> Observe -> Verify)   │
│  • Context Compaction + Bounded Memory Recall (`src/memory/`)              │
│  • Skill Loader (on-demand Markdown `skills/*/SKILL.md` playbooks)         │
│  • Specialist Delegation (background browser, coding CLI, research tasks)  │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ Unified tool calls (never bypasses policy)
┌───────────────────────────────▼────────────────────────────────────────────┐
│                 CENTRAL SECURITY & GOVERNANCE GATEWAY                      │
│  • `ToolDispatcher` (schema validation, timeouts, cancellation)            │
│  • `SecurityPolicy` (allow / ask / deny / safe-word / privilege-esc block) │
│  • Untrusted Data Boundary (tags web, screen, email, file text as data)    │
│  • Interactive Approval Flow (HUD approval cards + voice confirmation)     │
│  • Append-only `AuditStore` (SQLite, secret redaction, undo metadata)      │
└───────┬───────────────┬────────────────┬──────────────┬────────────────────┘
        │               │                │              │
┌───────▼──────┐ ┌──────▼───────┐ ┌──────▼──────┐ ┌─────▼────────────────────┐
│ Built-in     │ │ MCP Hub      │ │ Direct Lib  │ │ Specialist Sub-Agents    │
│ Capabilities │ │ (`mcp` SDK)  │ │ Tools       │ │ (isolated, cancellable)  │
│ • AppRegistry│ │ • hypruse    │ │ • File/Doc  │ │ • Web/Research agent     │
│   (XDG apps) │ │ • computer-  │ │   (pypdf,   │ │ • Browser task agent     │
│ • Memory     │ │   use-linux* │ │   docx,xlsx)│ │   (optional browser-use) │
│ • SystemInfo │ │ • playwright-│ │ • WebFetch/ │ │ • Coding agent           │
│ • Trash/Undo │ │   mcp        │ │   ddgs      │ │   (CLI: opencode/codex/  │
│ • Scheduler  │ │ • filesystem │ │ • Sandboxed │ │    claude/goose)         │
│   /Watchers  │ │ • any user   │ │   bash/py   │ │ • Isolated desktop       │
│              │ │   `mcp.json` │ │   (gated!)  │ │   (agent-workspace-linux)│
└──────────────┘ └──────────────┘ └─────────────┘ └──────────────────────────┘
*Benchmark side-by-side against `hypruse` on Hyprland 0.57.2 before choosing default.
```

### How an Unfamiliar Multi-Step Request Flows (No Hardcoded Handlers!)

Example: *"Open Helium in another workspace and search YouTube for Linux audio."*

1. **Understand & Plan:** The central agent sees available capabilities (`open_app`, `desktop_observe`, `desktop_ui`/`computer-use`, `playwright-mcp`, `web_search`). It chooses the best path dynamically — either:
   - launching Helium via `open_app("helium", workspace="9", url="https://www.youtube.com/results?search_query=Linux+audio")` and verifying the window/title/content via `desktop_observe` + `desktop_ui`/screenshot, **OR**
   - if the user says *"search and read me the top 3 results"*, using `playwright-mcp` (structured DOM) or `web_search` without stealing focus.
2. **Execute & Verify:** Every step returns grounded structured output (`ok`, `window_verified`, `accessibility_tree`, DOM snapshot, or error).
3. **Replan on Failure:** If an app lacks AT-SPI accessibility or a button isn't found, the agent adapts (switches from accessibility → screenshot/vision → alternative tool) instead of repeating the same failing call or guessing blindly.
4. **Honest Reporting:** The verifier checks whether the final state actually satisfies the user's goal. If only the workspace switched or the page didn't confirm results, it reports **partial success** clearly — never fabricating completion.

The **exact same loop** handles *"Find the largest log files in ~/Downloads and summarize the errors"*, *"Research RTX 5050 Linux drivers and save notes to a markdown file"*, *"Debug why my Python test fails"*, or *"Pause Spotify and set a 20-minute reminder"*.

---

## 8. Key Architectural Decisions: What Needs Custom Code vs. Reuse

| Genuinely Custom (Thin Glue — We Own) | Reused Open-Source (Battle-Tested) |
| :--- | :--- |
| `SecurityPolicy` & HUD approval cards + voice confirmation | `modelcontextprotocol/python-sdk` (MCP client transport & protocol) |
| `McpToolBridge` mapping external MCP schemas → `ToolRegistry` + `AuditStore` | `IlyasKhallouki/hypruse` (and benchmarked `agent-sh/computer-use-linux`) |
| Unified `AgentTaskRunner` (sync chat + async background tasks + HUD progress + voice narration + cancel) | `microsoft/playwright-mcp` (and optional `ChromeDevTools/chrome-devtools-mcp` / `browser-use`) |
| Grounded Planner/Verifier prompt & loop rules + task-state schema | `Pipecat 1.15.0` + `OpenWakeWord` + `Moonshine` + `Kokoro` |
| Quickshell Orb/HUD UI & PipeWire device/lifecycle glue | `pypdf`, `python-docx`, `openpyxl`, `readability-lxml`, `ddgs` (or MCP equivalents) |
| `AppRegistry` (XDG `.desktop` lookup + grounded window verify) | Optional coding CLIs (`opencode`/`claude`/`codex`/`goose`) & `agent-workspace-linux` |

---

## 9. Compatibility & Security Risks

| Risk | Severity | Mitigation |
| :--- | :--- | :--- |
| **Prompt injection from web pages, emails, PDFs, or screen text** | **High** | Wrap all external observations (`playwright-mcp`, `fetch`, `desktop_ui`, `screenshot`, file reads) with explicit untrusted-data framing; enforce `SecurityPolicy` centrally in Python so injected text can never auto-approve sensitive actions or disable gates. |
| **Unrestricted shell / code execution** | **High** | Never expose raw unrestricted root/bash. Use path allow-lists, deny privilege escalation (`sudo`/`doas`/`pkexec`/`su`/`run0`), require approval for destructive/install/network-mutating commands, truncate output, enforce timeouts, and log every invocation to `AuditStore`. |
| **MCP server supply-chain / rogue tool risk** | **Medium-High** | Pin server versions/paths inside project-owned `config/mcp.json` (gitignored personal overrides), never run arbitrary `npx @latest` automatically without approval, expose only allow-listed tools, and gate every external MCP tool through `SecurityPolicy` (default to `REQUIRE_APPROVAL` for unknown mutating tools!). |
| **Wayland input backend conflicts on Hyprland `0.57.2`** | **Medium** | Keep `hypruse` (`zwlr_virtual_pointer_v1`, zero plugins) as default. Never install Hyprland ABI-pinned plugins (`computer-use-wayland`). Test `computer-use-linux` non-destructively (read-only + safe disposable window) before enabling its input tools. |
| **Node.js / Chromium availability for `playwright-mcp`** | **Low-Medium** | Verify whether `node`/`npm` and Chromium/Helium CDP work locally inside project-owned paths before committing to `playwright-mcp`; keep a pure-Python fallback (`readability-lxml` + `ddgs` / `fetch`). |
| **`8 GB` VRAM / `16 GB` RAM budget** | **Medium** | Keep speech (`Moonshine` + `Kokoro`) on CPU (`0 MB` VRAM). Do not load heavy local VLMs alongside local LLMs. Use cloud Nemotron (or compact quantized local fallback when offline) for planning and vision only when accessibility/DOM is insufficient. |
| **Voice vs. Text Orchestrator divergence** | **Medium** | Today voice calls Pipecat's LLM loop while CLI/HUD text calls `JarvisOrchestrator`. Unify both onto a shared `ToolDispatcher` + `AgentTaskRunner` (voice fast-path answers simple turns immediately and delegates multi-step tasks asynchronously to the central runner). |
| **API key & secret leakage** | **Medium** | Keep `.env` out of Git, pass minimal scoped env vars to MCP subprocesses (never dump the entire `os.environ` with `NVIDIA_API_KEY` into third-party MCP servers!), and redact outputs before LLM/audit/logs. |

---

## 10. Proposed Incremental Migration Plan

Every milestone keeps existing voice, HUD, memory, audit, and tests green, with separate commits and zero force-pushes:

1. **Milestone A — Universal MCP Client Hub (`src/mcp/`):**
   - Add `mcp` (`modelcontextprotocol/python-sdk`) into our isolated `tools/voice/` (and decide single-venv alignment with Python 3.12).
   - Build `McpClientHub` + `config/mcp.json.example`, routing every discovered MCP tool through `ToolDispatcher`, `SecurityPolicy` (default-safe unknown-tool gating), untrusted-data framing, and `AuditStore`.
   - Connect `hypruse serve` as our first live MCP server and benchmark against the current subprocess adapter.
2. **Milestone B — Desktop Control Shootout (`hypruse` vs `computer-use-linux`):**
   - Download pinned prebuilt `computer-use-linux v0.7.75` binary into `tools/` (no global install, no `ydotoold` system changes yet).
   - Run a controlled Hyprland `0.57.2` benchmark: AT-SPI tree size/search, `typing` URL-bar protection, window focus checks, clicking, typing, scrolling, and background mode.
   - Standardize on the winner (or clean dual-adapter: `hypruse` pointer + `computer-use-linux` AT-SPI/terminal/indicator only if justified).
3. **Milestone C — General Agent Core & Async Task Runner (`src/agent/`):**
   - Upgrade `JarvisOrchestrator` with explicit **Plan → Act → Observe → Verify → Replan**, structured task state, step limits, cancellation, context compaction, and honest outcome verification.
   - Decouple voice's fast conversational loop from long-running multi-step tasks (speak live milestones, expose live plan steps in the Quickshell HUD).
   - Evaluate whether adopting `pydantic-ai` simplifies this layer vs. keeping our lean stdlib-friendly loop.
4. **Milestone D — Real Browser & Web Research (via MCP, zero site-specific handlers):**
   - Add `microsoft/playwright-mcp` (Apache-2.0) + lightweight web search/page extraction (`ddgs` / `fetch` MCP).
   - Test arbitrary unfamiliar web workflows end-to-end (research, search, extract, navigate, verify) with approval gates for logins/submissions/purchases.
5. **Milestone E — Files, Documents, System Info & Safe Shell/Code Execution:**
   - Add directory-scoped filesystem MCP / document readers (`pypdf`, `python-docx`, `openpyxl`) and a policy-gated shell/Python runner (with approval gates, trash/undo, no silent `sudo`).
   - Add optional coding-CLI delegation (`opencode` / `codex` / `claude` / `goose`) when installed.
6. **Milestone F — Skills, Memory Recall & Proactive Watchers:**
   - Add on-demand Markdown `skills/*/SKILL.md` discovery, versioned per-app notes (borrowed from `hyprhands`), FTS5/optional embedding recall, and simple user-requested watchers (`"notify me when..."` / scheduled tasks).

---

## 11. Questions for Review Before Implementation

1. **Python environment alignment:** Should we standardize running the main HUD/runtime on the existing isolated `tools/voice/` Python `3.12` venv (so `mcp`, `pipecat`, and future libraries share one clean environment) while keeping stdlib-only core tests runnable on system Python `3.14`?
2. **Desktop backend shootout:** Do you approve downloading the pinned MIT prebuilt `computer-use-linux v0.7.75` binary into `tools/` solely to benchmark it against `hypruse 0.17.0` on Hyprland `0.57.2`?
3. **Browser MCP:** Is installing Node/Playwright-MCP isolated under project-owned storage (or using system `node` if already installed) acceptable for general browser automation, alongside keeping Helium desktop-control available?
4. **Agent loop:** Do you prefer upgrading our existing lightweight `JarvisOrchestrator` (zero heavy framework lock-in, easy to audit) or migrating the planning loop to `pydantic-ai` (MIT, native MCP, typed structured outputs)?
5. **Shell / code execution policy:** What should the default approval mode be for routine read-only shell commands (e.g., `ls`, `df`, `uname`, `git status`) vs. mutating commands (file edits, package installs, script execution)?
