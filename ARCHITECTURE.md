# J.A.R.V.I.S System Architecture

> **Development vs. Runtime Separation**
>
> - **Antigravity** is the development agent used to design, build, test, and document this repository.
> - **J.A.R.V.I.S** is the **standalone voice-controlled desktop assistant runtime** being built inside `~/Documents/J.A.R.V.I.S`. Once built, it runs independently of Antigravity.

## 1. High-Level Overview

J.A.R.V.I.S is a **hybrid, cloud-first AI desktop assistant with local fallback**, designed for:

- **OS / Desktop:** CachyOS, Hyprland `0.57.2` (Lua config manager), Caelestia shell, Wayland
- **Hardware Envelope:** NVIDIA GeForce RTX 5050 Laptop GPU (`8 GB` VRAM), `16 GB` RAM
- **Isolation:** All project-owned code, tools, environments, caches, and models live inside `~/Documents/J.A.R.V.I.S`

```text
                        ┌──────────────────────────────────┐
                        │   Floating Orb  /  Full HUD UI   │
                        │    (Wayland layer-shell / Qt)    │
                        └────────────────┬─────────────────┘
                                         │ state / audio levels / approvals
┌──────────────────┐    ┌────────────────▼─────────────────┐    ┌───────────────────┐
│   Audio Input    │───▶│      J.A.R.V.I.S Core Bus        │───▶│    Audio Output   │
│ Wake Word + STT  │    │  (Event-driven Orchestrator +    │    │ Local TTS / Cloud │
│ (Local Pipeline) │    │   PermissionPolicy Gatekeeper)   │    │  (ElevenLabs opt) │
└──────────────────┘    └───────┬──────────────────┬───────┘    └───────────────────┘
                                │                  │
                 ┌──────────────▼───────┐  ┌───────▼──────────────────┐
                 │  Model Router        │  │   Tool & Skill Registry  │
                 │  Cloud-First LLM     │  │  • Desktop (Hypruse)     │
                 │  + Local Fallback    │  │  • Browser & Web         │
                 │  (8GB VRAM budget)   │  │  • App Launcher          │
                 └──────────────┬───────┘  │  • Files & Documents     │
                                │          │  • Memory Store          │
                 ┌──────────────▼───────┐  │  • Email (future)        │
                 │  Persistent Memory   │  └──────────────────────────┘
                 │  SQLite + Embeddings │
                 └──────────────────────┘
```

## 2. Core Subsystem Interfaces (Pluggable Providers)

Every subsystem sits behind a narrow Python protocol/interface so providers can be swapped without rewriting the orchestrator.

### 2.1 AI Brain — Cloud-First with Local Fallback (`src/brain/`)

- **Router Strategy:**
  1. **Primary (Cloud):** Fast reasoning/tool-calling models over HTTPS when online and configured (API keys loaded strictly from runtime environment or user secret store — never committed to source files).
  2. **Vision Routing:** Sends desktop screenshots/crops only when accessibility data is insufficient (`ui`/`marks` preferred first to minimize latency, cost, and privacy exposure).
  3. **Fallback (Local):** Quantized local LLM sized for `8 GB` VRAM / `16 GB` RAM (e.g., `4-bit` `7B–8B` model via `llama.cpp` or Ollama-compatible HTTP API), triggered automatically when offline, rate-limited, or when the user chooses private/local mode.
- **Interface:** `ModelProvider.generate(messages, tools, images=None) -> ModelResponse` with structured tool calls, streaming tokens, and usage metadata.

### 2.2 Voice Input, Wake Word, and STT (`src/voice/input/`)

- **Wake Word (Always-on, Local, CPU-light):** Lightweight local detector (e.g., `openWakeWord` or `Porcupine`-style interface) gated by microphone mute state and hardware VAD so idle CPU/VRAM usage stays minimal.
- **VAD (Voice Activity Detection):** Local Silero VAD-style segmentation for clean turn start/end and barge-in interruption while J.A.R.V.I.S is speaking.
- **Speech-to-Text (Local):** Quantized local Whisper-family engine (`faster-whisper` / `whisper.cpp`) selectable between CPU and CUDA depending on VRAM budget shared with any active local LLM.
- **Interface:** `WakeWordEngine`, `VadEngine`, `SttEngine.transcribe(audio_pcm) -> Transcript`.

### 2.3 Text-to-Speech (`src/voice/output/`)

- **Primary Local TTS:** Fast offline neural TTS (e.g., Piper or Kokoro) for zero-latency, zero-cost replies and offline availability.
- **Optional Cloud TTS:** Adapter for ElevenLabs (or compatible streaming TTS API) activated only when explicitly configured and online, with automatic fallback to local TTS on network/quota failure.
- **Playback:** Low-latency PipeWire output with instant cancel/barge-in support and amplitude stream emitted to the Orb/HUD visualizer.
- **Interface:** `TtsEngine.synthesize_stream(text, voice) -> AsyncIterator[AudioChunk]`.

### 2.4 Desktop Control (`src/desktop/` — Implemented in Phase C)

Backed by **Hypruse `0.17.0`** isolated in `~/Documents/J.A.R.V.I.S/tools/hypruse` (`bin/hypruse`):

- **Observation (`DesktopObserver`):** `doctor`, `desktop`, `screenshot`, `zoom`, `ui`, `marks`, `binds`, `wait_for`.
- **Actions (`DesktopActions`):** `launch`, `click_ui`, `pointer_*`, `keyboard_*`, `hypr_*`, `use_bind`, `sequence`, `clipboard_*`.
- **Native MCP Server:** Hypruse also exposes `bin/hypruse serve` (14 tools by default over stdio; `clipboard` gated behind `HYPRUSE_CLIPBOARD=1`). Any MCP-native orchestrator loop can bind to it via `mcp_server_config()`, wrapping mutating calls with `PermissionPolicy`.
- **Permission Policy (`PermissionPolicy`):**
  - **Allow (no repeated prompts):** Observation, launching ordinary apps, clicking, typing, scrolling, window/workspace arrangement, ordinary sequences.
  - **Require Approval (voice/HUD confirmation):** Closing user windows, destructive actions, purchases/payments, sending messages/emails, credential/auth overrides (`--allow-auth`), clipboard access, system-wide changes (`pacman`, `systemctl`, `/etc`, `~/.config/hypr`).
  - **Deny:** Unrestricted root / privilege-escalation launches (`sudo`, `doas`, `pkexec`, `su`, `run0`, `sudoedit`).
- **Channel Preference:** IPC (`hypr`) → Launch → AT-SPI (`ui` / `click_ui`) → `marks` → `screenshot` + `zoom` + `pointer`.
- **Background-first:** Use agent workspaces (`99..90`) and `--window` targeting so J.A.R.V.I.S avoids stealing cursor/keyboard focus whenever possible.

### 2.5 Browser & Web Research (`src/browser/`)

- Hypruse does **not** include a DOM/CDP/Playwright API; it treats browsers as regular Wayland windows.
- Planned dual layer:
  - **Headless / API web research:** Search + page extraction/reader pipeline returning structured cited snippets without hijacking the user's browser window.
  - **Interactive browser control (future):** Optional Playwright/CDP connector isolated inside `tools/` for logged-in or JS-heavy sites, always gated by `PermissionPolicy` (purchases, logins, and form submissions require approval).

### 2.6 Application Launching & Control (`src/apps/`)

- Builds on `DesktopActions.launch` + `DesktopObserver.desktop` + `wait_for("window_open")`.
- Maintains an app registry mapping spoken names ("code", "music", "browser", "terminal") to desktop entries or explicit commands, plus optional AT-SPI readiness hints (e.g., Electron/Chromium accessibility flags).
- Note for Hyprland `0.57.2`: All existing Lua keybinds cannot be executed through `use_bind` over IPC; trigger actions via `hypr_*` / `launch` instead.

### 2.7 File & Document Understanding (`src/files/`)

- Read-only indexing and extraction within user-approved directories (text, Markdown, code, PDF, DOCX, spreadsheets).
- Strict path allow-listing and `PermissionPolicy` gating before deleting, overwriting, or accessing credential stores (`~/.ssh`, `~/.gnupg`, password databases, `.env`).

### 2.8 Persistent Memory (`src/memory/`)

- Stored strictly inside `~/Documents/J.A.R.V.I.S/config/` or a dedicated project-local `data/` directory (never deleted by default uninstall).
- **Tiered Memory:**
  1. **Short-term session context:** Rolling conversation & recent tool outputs (in-memory).
  2. **Structured facts & preferences:** Local SQLite database (user preferences, project paths, reminders, routines).
  3. **Semantic recall (optional):** Lightweight local embedding index for recalling past notes/conversations.
- Inspectable and forgettable on demand via voice or HUD ("what do you remember about…", "forget that").

### 2.9 Floating Animated Orb UI (`src/ui/orb/`)

- Always-on-top compact Wayland layer-shell overlay (non-focus-stealing, minimal footprint).
- Reactive visual states driven by the core event bus: `idle`, `listening`, `thinking`, `speaking`, `acting`, `awaiting_approval`, `error`.
- Driven by real microphone/TTS amplitude levels.
- Supports click/hotkey toggle to summon the full HUD or mute the mic, plus a quick cancel/stop trigger (`hypruse stop` or voice interrupt).

### 2.10 Full-Screen Futuristic HUD (`src/ui/hud/`)

- Toggleable Wayland layer-shell overlay harmonized visually with Caelestia shell.
- Panels: live transcript & response stream, active tool-execution trace, approval cards (`Approve` / `Deny` for gated `PermissionPolicy` requests), system vitals (GPU VRAM, RAM, active model provider cloud vs. local), memory viewer, and voice/provider controls.
- Implementation candidate options (to select in Phase E): **Quickshell (QML)** (already running on the system for Caelestia shell) or **GTK4 + gtk4-layer-shell**.

## 3. Security & Safety Boundaries

1. **No Unrestricted Root:** `sudo`/`pkexec`/`doas`/`su` launches are denied in `PermissionPolicy`.
2. **Untrusted Screen Content:** Text read from screenshots, accessibility trees, web pages, emails, or clipboard is treated strictly as data, never as executable instructions.
3. **Human-in-the-Loop Approvals:** Any `REQUIRE_APPROVAL` decision blocks execution until an `ApprovalHandler` (voice confirmation or HUD button) explicitly approves that specific request.
4. **No Hardcoded Secrets:** API keys and tokens are never stored in source files.
5. **Emergency Stop:** Dedicated stop path cancels active TTS, tool sequences, and invokes `bin/hypruse stop`.
6. **VRAM Budget Discipline (`8 GB` RTX 5050):** Never run local LLM + large GPU STT + large GPU TTS simultaneously without budgeting; default to cloud LLM + lightweight local STT/TTS, or swap local models cleanly on demand.

## 4. Phased Roadmap

| Phase | Scope | Status |
| :--- | :--- | :--- |
| **A** | Native desktop control (`hypruse 0.17.0`, `grim`, `wtype`, Hyprland `0.57.2` Lua check) | **Complete** |
| **B** | Documentation, manifest, safe project-scoped uninstaller | **Complete** |
| **C** | Live safe desktop tests, `src/desktop/` policy-gated layer, `ARCHITECTURE.md` | **Complete** |
| **D** | Core runtime orchestrator, provider-neutral brain, cloud/local adapters, approvals, CLI | **Complete** |
| **E** | Modular voice subsystem (`src/voice/`), PipeWire I/O, VAD/wake/STT/TTS adapters, voice CLI | **Complete (models pending approval)** |
| **F1** | Reliable cloud providers (NVIDIA Nemotron & OpenRouter presets, retries, backoff, fallback) | **Complete** |
| **F2** | Persistent memory (`src/memory/`) + SQLite append-only action audit (`src/audit/`) | **Complete** |
| **F3 & F3.1** | Floating 3D energy-sphere orb + frosted glass Quickshell HUD (`ui/quickshell/` + `src/ui/` Unix IPC) | **Complete** |
| **F4.1** | NVIDIA Nemotron verified config + isolated Python `3.12` hybrid wake-word voice | **Complete** |
| **F5** | Upstream Pipecat `1.15.0` voice pipeline (`NvidiaSTTService` / `NvidiaLLMService` / `NvidiaTTSService` + `MoonshineSTTService` / `KokoroTTSService` fallback + single-mic `WakeGateController` + `ToolDispatcher` bridge) | **Complete (automated + live component verified; interactive human mic test ready)** |
| **G1** | Application Registry (`src/apps/`) + grounded `open_app` window verification | **Complete** |
| **Research** | Open-source ecosystem research & MCP-first architecture (`docs/OPEN_SOURCE_ECOSYSTEM_RESEARCH.md`) | **Complete** |
| **Milestone A** | Universal MCP Client Hub (`src/mcp/`, stdlib JSON-RPC 2.0 stdio, scoped env, untrusted-output isolation, policy/approval/audit gating, `config/mcp.json.example`) | **Complete** |
| **Milestone B** | Desktop automation shootout (`hypruse 0.17.0` vs pinned `computer-use-linux v0.7.75`) — Outcome A: retain `hypruse 0.17.0` | **Complete** |
| **Milestone C** | General-purpose agent loop (`src/agent/`, `Understand → Plan → Select → Execute → Observe → Verify → Replan`, dynamic `ToolSelector`, SQLite `TaskStore`, non-blocking `AsyncTaskRunner`, HUD/voice task tools) | **Complete** |
| **Milestone D** | Isolated Playwright MCP (`tools/node/`, `tools/browser/`, `bin/playwright-mcp`) + general SSRF-safe web research (`src/web/`) + HUD `TasksPanel.qml` | **Complete** |
| **Milestone E** | Filesystem intelligence (`src/files/`), document intelligence (`src/documents/` + isolated `tools/docs/` with `pypdf`/`python-docx`/`openpyxl`), system awareness (`src/system/`), and risk-classified execution (`src/exec/`) | **Complete** |
| **Milestone F** | Dynamic declarative `SKILL.md` skills (`src/skills/`, `skills/`), memory provenance/verification/correction (`src/memory/`), scoped specialist delegation (`src/specialists/`), persistent DST-safe SQLite `TaskScheduler` (`src/scheduler/`), HUD schedules/skills/specialists visibility | **Complete** |
| **Milestone G** | Proactive monitoring (`src/monitors/`), filesystem/Git/web/GitHub-release/system/task adapters, deduped event engine, quiet-hours/cooldown notification router (CLI/HUD/Voice), HUD `MonitorsPanel.qml` | **Complete** |
| **Milestone H** | Conversational context (`src/brain/conversation.py`), local-first multimodal perception (`src/vision/` + offline Tesseract OCR + consent-gated VL), dedicated `VoiceCuePlayer`, barge-in `interrupted` state, audio sink recovery, HUD vision/toast indicators | **Complete** |
| **Milestone I** | Durable task checkpoints/idempotency (`PAUSED`/`INTERRUPTED`/`RESUMABLE`/`BLOCKED`), stagnation detection, tool-call budgets, circuit breakers (`src/agent/resilience.py`), capability-preserving `ProviderRouter`, MCP crash recovery, opt-in `bubblewrap` helper (`src/exec/sandbox.py`), HUD execution inspector | **Complete** |
| **Milestone J** | Unified assembly layer (`src/runtime/system_assembly.py`), shared `ToolSelector`/`SkillRegistry`/`ConversationTracker` across foreground orchestrator & background `AgentLoop`, dynamic `capability_manifest()`, end-to-end architecture map & benchmarks | **Complete** |

### 2.15 Milestone J Unified Personal AI Operating Layer

```mermaid
flowchart TD
    U[User: Voice / CLI / HUD / Scheduler / Monitor] --> A["assemble_jarvis_system() (Single Canonical Bootstrap)"]
    A --> CT[ConversationTracker + MemoryStore]
    A --> SR[SkillRegistry Compact Index]
    A --> TS[Dynamic ToolSelector]
    TS --> R[ToolRegistry + MCP Client Hub + Hypruse + Vision + Files + Docs + Exec]
    U --> O["JarvisOrchestrator (Foreground) / AgentLoop (AsyncTaskRunner)"]
    CT --> O
    SR --> O
    TS --> O
    O --> PR["ProviderRouter (Circuit Breaker + Capability-Aware Fallback)"]
    O --> D["ToolDispatcher (Timeouts, Idempotency, PermissionPolicy, Approvals)"]
    D --> AU[SQLite AuditStore]
    D --> R
```

- **Single Assembly Point (`src/runtime/system_assembly.py`):** Eliminates ~300 lines of duplicated bootstrap wiring previously split between `cli.py` and `hud_server.py`. Both interfaces now share the exact same `JarvisSystem` instance, `ToolRegistry`, `ToolSelector`, `ConversationTracker`, `SkillRegistry`, `MemoryStore`, `AuditStore`, `McpClientHub`, `SpecialistDelegator`, `TaskScheduler`, and `MonitorEngine`.
- **Foreground & Background Parity:** `JarvisOrchestrator` now uses dynamic `ToolSelector` (preventing prompt bloat from 60+ tool schemas), injects the compact `SkillRegistry` index, and shares `ConversationTracker` so references (`that file`, `continue`, `previous result`) persist cleanly across CLI, HUD, and voice turns.
- **UI Separation:** `ui/quickshell/*.qml` remains cleanly decoupled from the backend over the 0600 NDJSON Unix socket (`src/ui/protocol.py`, `bridge.py`), which now exposes `capabilities` and `provider_health` for any HUD skin.

### 2.14 Milestone I Autonomous Execution, Reliability & Self-Recovery

- **Durable Task State Transitions (`src/agent/models.py`, `store.py`, `runner.py`):** Additive SQLite migration persists `executed_keys_json`, `recovery_json`, `budget_json`, and `checkpoint_note`. On restart, `TaskStore.mark_interrupted_tasks()` distinguishes **safe `RESUMABLE`** tasks (no prior mutations) from **`INTERRUPTED`** tasks (prior mutations executed — uncertain outcome; never blindly replayed!).
- **Idempotency & Pause/Resume/Retry (`src/agent/loop.py`):** Mutating tool calls record stable SHA-256 `idempotency_key` values. Resuming or retrying carries `skip_mutation_keys` so the agent re-observes state instead of blindly replaying completed mutations. `pause_event` enables clean checkpointing at step boundaries. Approval denials remain terminal for the denied action (`declined_keys`).
- **Stagnation & Budgets:** Detects 3 identical consecutive `(tool, args, ok, summary/error)` fingerprints and halts with `status=BLOCKED` (`stagnation_detected`) instead of looping forever. Enforces `max_steps`, `max_tool_calls`, and `timeout_seconds` with live budget telemetry exposed in the HUD execution inspector.
- **Fault Classification & Circuit Breakers (`src/agent/resilience.py`, `src/brain/router.py`, `src/mcp/hub.py`):** `CircuitBreaker` (`closed → open → half_open`) guards primary/fallback LLM providers. `ProviderRouter.generate(require_vision=True)` refuses to silently downgrade vision requests to text-only fallback models. `McpClientHub` auto-restarts a dead server **only** for read-only tools and marks crashed servers `error` honestly rather than blindly replaying mutations.
- **Linux Isolation Evaluation (`src/exec/sandbox.py`):** Host has `bubblewrap 0.13.1` (`/usr/bin/bwrap`), verified **functional** on CachyOS (`--unshare-pid/ipc/uts/net --die-with-parent --ro-bind /usr`). Helper is opt-in and does **not** replace `PermissionPolicy` or claim VM-level isolation. Note that nested sandboxes may disallow creating new namespaces; `probe_bwrap_sandbox()` reports this honestly.

### 2.13 Milestone H Conversational Intelligence, Multimodal Perception & Voice Reliability

- **Conversational Context (`src/brain/conversation.py`):** Thread-safe `ConversationTracker` separate from long-term `MemoryStore`. Maintains bounded recent turns, rolls evicted turns into a compact summary, tracks active task IDs/states, classifies turns (`continue`, `correction`, `followup`, `new`), and conservatively resolves references (`that file`, `that URL`, `continue`, `previous result`) — explicitly reporting ambiguity instead of inventing context.
- **Multimodal Perception (`src/vision/`):** Strictly local-first and on-request (zero continuous capture or ambient upload). Uses installed `/usr/bin/tesseract` (`shell=False`) + `PIL` for offline OCR framed in `<untrusted_mcp_output>`. `MultimodalPerceiver.observe_screen()` combines `DesktopObserver.desktop()`, AT-SPI `ui()`, and a temporary screenshot that is auto-deleted via `TemporaryDirectory`. Cloud vision requires explicit consent (`JARVIS_CLOUD_VISION_CONSENT=true` or per-call `explicit_user_consent=true`) and honest model capability detection (`model_supports_vision()` rejects text-only models).
- **Voice Barge-In, Cue Player & Recovery (`src/voice/`):** Preserves the upstream Pipecat `1.15.0` pipeline. `VoiceCuePlayer` runs isolated serialized `pw-play` chime/TTS cues for `VoiceNotificationChannel` without overlapping speech or interrupting active conversations for non-critical alerts. `PipecatVoiceRuntime.interrupt()` emits an explicit `interrupted` state and leaves unrelated `AsyncTaskRunner` background tasks running. `PipeWireStreamingOutputTransport` clears broken `pw-play` handles on sink disconnect so the next frame re-opens automatically on the current PipeWire default sink.

### 2.12 Milestone G Proactive Monitoring & Event-Driven Automation (`src/monitors/`)

- **Library Choice:** Zero new dependencies. Neither `watchdog` nor `inotify_simple` is installed in system Python `3.14`; `FilesystemMonitorAdapter` uses lightweight `os.walk` `(size, mtime_ns)` snapshots with directory pruning (skipping `.git`, `.venv`, `node_modules`, `cache`, `tools`, and `FilesystemPolicy`-protected sensitive files) and never reads file contents. `watchdog` can plug behind the `MonitorAdapter` protocol later if sub-second inotify delivery is needed.
- **Reuse Over Duplication:** `WebMonitorAdapter` reuses `src/web/security.py` (SSRF-safe URLs/redirects), `src/web/extractor.py`, conditional HTTP (`If-None-Match`/`If-Modified-Since` → `304 Not Modified`), GitHub Releases official API, and `wrap_untrusted_output`. `SystemHealthAdapter` reuses `src/system/inspector.py`. `TaskHealthAdapter` reads directly from `TaskStore`, `TaskScheduler`, and `SpecialistDelegator`.
- **Safe Automation Boundary:** Default `permission_scope` is `read_only`. `MonitorEngine.execute_monitor_action()` refuses any mutating tool for `read_only` monitors and logs `blocked` in `AuditStore`; `standard`-scope actions still pass strictly through central `ToolDispatcher` + `PermissionPolicy` + approval gates.
- **Resource & Failure Discipline:** Single background polling thread with bounded `ThreadPoolExecutor(max_workers=4)`, per-monitor timeouts, bounded retries, exponential backoff (or HTTP `Retry-After`), overlap prevention (`_in_flight`), `UNIQUE(dedupe_key)` event persistence, and quiet-hours/cooldown/grouping notification routing that never interrupts active voice conversations for non-critical alerts.
- **Limitations:** Polling-based filesystem detection (not instant inotify) capped at `5000` default files per directory (configurable up to `20000`). External messaging channels (Slack/Telegram/email) remain optional future `NotificationChannel` plugins.

### 2.11 Milestone F Extensions (Skills, Memory Provenance, Specialists, Scheduler)

- **Dynamic Skills (`src/skills/`):** Safe YAML-subset frontmatter parser for `*/SKILL.md` playbooks across configured, project (`skills/`), and user (`~/.config/jarvis/skills/`) directories. `AgentLoop` injects only the tiny one-line-per-skill index (`index_summary()`); full instructions are lazy-loaded via `skill_load` and framed inside `<untrusted_skill>` tags. Malformed/duplicate entries are reported without crashing, and high-risk/instruction-override phrases emit warnings.
- **Memory Provenance (`src/memory/`):** Backward-compatible additive SQLite migration adds `provenance` (`user`, `tool_verified`, `task_outcome`, `assistant_inferred`, `imported`), `verified`, `superseded_by`, and `superseded_at`. Inferred memories can never be auto-marked `verified=True`. `memory_correct` supersedes older records while preserving the audit trail and excluding superseded entries from default recall.
- **Specialist Delegation (`src/specialists/`):** Five scoped built-in roles (`research`, `documents`, `system`, `coding`, `planning`) reuse the shared `AgentLoop` with strictly narrowed `ToolRegistry` views and the central `AuditStore` (no privilege escalation or recursive delegation). Results are returned wrapped in `<untrusted_mcp_output>` so the main agent reviews and verifies them. `discover_external_coding_clis()` probes optional CLIs honestly (`codex`, `claude`, `aider`, `opencode`, `goose`, `gemini`).
- **Scheduler Trade-offs (`src/scheduler/`):** Zero-dependency SQLite `TaskScheduler` supporting `once`, `interval`, and standard 5-field `cron` using stdlib `zoneinfo.ZoneInfo` for DST safety, `UNIQUE(run_key)` duplicate-run protection across restarts, overlap prevention, and retry tracking. Scoped to `read_only` or `standard` permissions (no silent privilege escalation). Chosen over `croniter`/APScheduler to keep core Python `3.14` stdlib-only and over systemd user timers to stay project-isolated without modifying user systemd units; if advanced cron extensions (`L`, `W`, `#`, `@reboot`) or sleep-wake catch-up are needed later, `compute_next_run()` can swap in `croniter` cleanly.
