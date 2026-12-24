# Milestone B — Empirical Desktop Automation Benchmark

> **Date:** 2026-12-25  
> **Host:** CachyOS Linux, Hyprland `0.57.2` (Lua config manager, commit `11cbc6c5`), `grim 1.5.0`, `wtype 0.4`, `ydotool` / `ydotoold` (PID `1220`, `/dev/uinput` read/write), `at-spi` bus reachable (`org.a11y.Status.IsEnabled = false`).  
> **Test Environment:** Isolated workspace `9`; user's real workspace `1` (Helium), workspace `2` (VS Code), and `special:music` (Spotify) preserved untouched.  
> **Method:** Both servers connected persistently via `src/mcp/stdio_client.py` (`McpStdioClient`, JSON-RPC `2.0` stdio, protocol `2024-11-05`). Every interactive action verified against ground-truth in-app event logs (`tests/disposable_gtk_app.py`) or live `hyprctl -j` state — **never** treating exit code `0` or `ok: true` alone as proof of success.

---

## 1. Installed Benchmark Artifacts (Isolated, Git-Ignored)

Downloaded into `tools/computer-use-linux/` (no system installation, no root, no Hyprland config changes):

| File | Size | SHA-256 (verified against upstream `.sha256` sidecar) |
| :--- | ---: | :--- |
| `computer-use-linux` (`v0.7.75`, `x86_64-unknown-linux-gnu`) | `16 MB` | `943d8f71fe8120bf991f2e7e7f6bd1c2cf202315573bdaea310b3b0616c116fe` ✅ |
| `computer-use-linux-indicator` (`v0.7.75`, `x86_64-unknown-linux-gnu`) | `3.2 MB` | `62b6edc94b2ed88c1c5c16e34b8a9d49985db9040ff553704266b43f710666ab` ✅ |

Existing baseline: **`hypruse 0.17.0`** at `bin/hypruse` (isolated in `tools/hypruse/`).

> **Note on host tooling:** `node` and `npm` are not currently installed on `PATH` (relevant for Milestone D's isolated Node setup).

---

## 2. Server Baseline, Prompt Cost & Resource Footprint

| Metric | `hypruse 0.17.0` | `computer-use-linux v0.7.75` | Winner |
| :--- | ---: | ---: | :--- |
| **Cold start + `initialize` handshake** | `545.7 ms` | **`20.3 ms`** | `computer-use-linux` (27× faster cold start) |
| **`tools/list` latency** | **`2.0 ms`** | `12.7 ms` | `hypruse` |
| **Exposed MCP tool count** | `14` | `21` | — |
| **Tool schema payload (`tools/list`)** | **`17,987 bytes`** (~4.5K tokens) | `101,794 bytes` (~25K tokens) | **`hypruse` (5.7× smaller context cost)** |
| **RSS (idle)** | `77.4 MB` (`77,420 KB`) | **`28.1 MB`** (`28,076 KB`) | `computer-use-linux` |
| **RSS (after benchmark workload)** | `93.7 MB` (`93,728 KB`) | **`62.5 MB`** (`62,516 KB`) | `computer-use-linux` |
| **Process cleanup on MCP close** | **Clean (0 orphans)** | **Orphaned `computer-use-linux-indicator` (PID `253056`)** | **`hypruse`** |
| **Doctor readiness (no config changes)** | **11/11 `[ok]`** | Blocked on `org.a11y.Status.IsEnabled=false` (`can_build_accessibility_tree: false`) | **`hypruse`** |

---

## 3. Test-by-Test Empirical Results (Tasks 1–15)

| # | Benchmark Task | `hypruse 0.17.0` | `computer-use-linux v0.7.75` | Verified Winner |
| :---: | :--- | :--- | :--- | :--- |
| **1–2** | Desktop snapshot & window enumeration (5×) | **5/5 verified** — `3.0 / 3.2 / 6.0 ms` (min/med/max), `1,825 B` (includes monitors, workspaces, geometry) | **5/5 verified** — `15.1 / 17.9 / 25.8 ms` (`focused_window`: `17.2 ms`), `1,065 B` | **`hypruse` (5.6× faster)** |
| **3** | Identify specific window (`JARVIS-PhaseC-Test-App`) | **Pass** (`7.0 ms`) | **Pass** (`25.6 ms`, integer `window_id: 94806382992496`) | **`hypruse` (3.7× faster)** |
| **4–5** | Launch installed app & verify window appeared | **Pass** (`398.4 ms`, returned exact `address`, `class`, `title`, `workspace: 9`, focus note) | **N/A — Missing tool** (`run_shell` disabled by default) | **`hypruse`** |
| **6** | Switch workspaces & locate window | **Pass** (`4.5 ms` → ws `1`, `7.5 ms` → ws `9`, verified via `hyprctl`) | **N/A — Missing tool** | **`hypruse`** |
| **7** | Focus specific window | **Pass (verified)** — `5.2 ms` | **Pass (verified)** — `72.9 ms` | **`hypruse` (14× faster)** |
| **8** | Read GTK 3 accessibility tree (3×, no global setting edits) | **3/3 Pass** — `22.1 / 23.1 / 50.4 ms`, `207 B` (found `Increment Counter` & all controls) | **0/3 Fail** — `42.0 / 47.5 / 430.0 ms`, `1,668 B` (`accessibility_error: "GNOME accessibility is disabled; call setup_accessibility first."`) | **`hypruse`** |
| **9** | Locate & click UI button (`Increment Counter`, in-app JSON verified) | **Pass (verified in app)** — `104.6 ms` | **Fail** — `162.9 ms` (`No cached accessibility node matched...`) | **`hypruse`** |
| **10** | Type text into `Test Entry` (in-app JSON verified) | **Pass (verified in app)** — `105.7 ms` | **Pass (verified in app)** — `227.5 ms` (via `wtype`; reported focused editable field accurately & warned contents unverified) | **`hypruse` (2.2× faster)** *(note: CUL gave richer diagnostic text)* |
| **11** | Keyboard shortcut `Ctrl+k` (in-app JSON verified) | **Pass (verified in app)** — `76.9 ms` (`ctrl+k`) | **Pass (verified in app)** — `498.4 ms` (`Control_L+k` missed; `Ctrl+k` succeeded) | **`hypruse` (6.5× faster)** |
| **12** | Pointer scroll & move/click | **Scroll Pass (verified `delta=1`)** — `30.2 ms`; move `8.0 ms` | **Scroll SILENT NO-OP** (`raw_ok: true`, **`verified_events_delta: 0`**, `1,020.9 ms`!); coord click `raw_ok: true` (`455.6 ms`, did not hit button → `button_clicked_total` stayed `1`) | **`hypruse` (critical reliability win)** |
| **13** | Window screenshot capture | **Pass** — `55.5 ms`, JPEG (`126,804` b64 chars) | **Pass** — `598.1 ms`, PNG (`648,248` b64 chars) | **`hypruse` (10.8× faster, 5.1× smaller)** |
| **14** | Stale reference detection | **Pass** — refused `0xdeadbeef0000` cleanly in `2.3 ms` | **Pass** on missing selector (`168.1 ms`); `snapshot_id` staleness test could not execute because Task 8 returned an empty tree | **`hypruse`** |
| **15** | Failure recovery (re-observe → succeed) | **Pass** — re-read `ui` → `click_ui` verified in app | Blocked on empty AT-SPI tree | **`hypruse`** |

---

## 4. Realistic Multi-Step Scenario: Helium Browser + Local Test Page

Launched real installed `/usr/bin/helium-browser` with a disposable profile (`--user-data-dir`, `--no-first-run`, `--force-renderer-accessibility`, `ACCESSIBILITY_ENABLED=1`, `GNOME_ACCESSIBILITY=1`) pointing at a temporary `127.0.0.1` test page (`JARVIS-Bench-Page`) on workspace `9`:

| Step | `hypruse 0.17.0` | `computer-use-linux v0.7.75` |
| :--- | :--- | :--- |
| **Read browser AT-SPI tree** | **Pass (`27.0 ms`, `224 B`)** — extracted `Benchmark Click Me` button and `Search input` field with exact global click coords | **Fail (`84.1 ms`, `1,712 B`)** — `accessibility_tree: []`, `"GNOME accessibility is disabled; call setup_accessibility first."` |
| **Click `Benchmark Click Me` button** | **Pass (`ok: true`, `112.8 ms`)** | **Fail (`ok: false`, `145.8 ms`)** — no cached node |
| **Window screenshot** | **Pass (`17.1 ms`, JPEG `80,936` b64 chars)** | **Pass (`527.3 ms`, PNG `340,272` b64 chars)** — 30.8× slower |

*Caveat:* Even with `hypruse`, desktop AT-SPI is **not** a substitute for real DOM automation on complex logged-in websites or browsers launched without `--force-renderer-accessibility`. Milestone D (`playwright-mcp`) addresses general web workflows properly.

---

## 5. Additional Real-World Findings & Failure Analysis

1. **Why `computer-use-linux` failed Tasks 8, 9, and Helium AT-SPI (0/3):**
   - Both GTK 3 and Helium (with flags) were actively serving live AT-SPI trees over `unix:path=/run/user/1000/at-spi/bus_0`.
   - `hypruse` connects directly to the session accessibility bus and reads those live trees immediately with **zero global setting changes**.
   - `computer-use-linux` checks `org.a11y.Status.IsEnabled` / GNOME `toolkit-accessibility` (`false` on stock CachyOS/Hyprland) and **refuses to extract the tree** until `setup_accessibility` toggles that global switch. *(We intentionally did not mutate the user's global accessibility state during this benchmark.)*
2. **Silent scroll false positive on `computer-use-linux`:**
   - Task 12 `scroll` returned `raw_ok: true` after `1,020.9 ms`, yet the GTK window logged **`0` scroll events**. Under `hypruse`, the exact same target coordinates produced a verified `scroll_changed` event in `30.2 ms`.
3. **Orphaned indicator helper process:**
   - After `McpStdioClient.close()` terminated `computer-use-linux`, its spawned overlay child `computer-use-linux-indicator` (PID `253056`) remained alive and had to be killed manually.
4. **Hyprland `0.57.2` Lua compatibility:**
   - Even direct `hyprctl dispatch "closewindow address:..."` fails on Hyprland `0.57.2`'s Lua dispatch syntax (`error: ')' expected near 'address'`). `hypruse 0.17.0` already handles Hyprland `0.57.2` Lua IPC natively.
5. **Where `computer-use-linux` IS genuinely stronger (for future reference):**
   - Much smaller Rust binary/RSS (`28 MB` idle vs `77 MB`), 27× faster cold start (moot with persistent MCP), cross-compositor support (GNOME/KDE/niri/Sway/COSMIC/X11), explicit `snapshot_id` staleness guards, richer `type_text` editable-field feedback, and niche channels (`kitty`/`wezterm`/`tmux`/`screen` remote input, `drag`, DevTools tab delivery, `run_batch`).

---

## 6. Security & Dependency Comparison

| Aspect | `hypruse 0.17.0` | `computer-use-linux v0.7.75` |
| :--- | :--- | :--- |
| **Input privileges / daemons** | `zwlr_virtual_pointer_v1` + Hyprland `sendshortcut` + `wtype` (**no `/dev/uinput`, no daemon, no root**) | Relies on `/dev/uinput` (`ydotoold`) + `wtype` on Hyprland |
| **Global config mutations** | None required | Recommends `setup_accessibility` (flips global AT-SPI status) |
| **Optional shell tool** | None | `run_shell` disabled by default (`COMPUTER_USE_LINUX_ENABLE_SHELL=1`) |
| **Tool schema token bloat** | Low (`18 KB`) | High (`102 KB` — hurts latency & LLM context on every turn!) |
| **Maintenance & license** | MIT, Python, active (`2026-12-24`, Hyprland-focused) | MIT, Rust, very active (`2026-12-24`, multi-compositor) |

---

## 7. Architectural Recommendation

### **Selected Outcome: A — Retain `hypruse 0.17.0` as the Primary Desktop Backend**

On this actual **CachyOS + Hyprland `0.57.2` Lua** machine, `hypruse 0.17.0` is **decisively faster (2×–31×), 5.7× cheaper in LLM tool-schema tokens, cleaner in process lifecycle, strictly better at Hyprland-native control (`launch`, `workspace`, Lua dispatch), requires zero `/dev/uinput` or global accessibility toggles, and succeeded on tasks where `computer-use-linux v0.7.75` either failed outright (AT-SPI, element click) or silently no-op'd (scroll).**

**Recommended concrete next steps (without duplicating backends):**
1. **Keep `hypruse 0.17.0` as the sole default desktop backend** (no `computer-use-linux` registration by default — avoid paying ~25K extra tokens/turn and risking orphaned overlay helpers).
2. **Switch J.A.R.V.I.S.'s desktop calls to persistent `hypruse serve` over our Milestone A MCP Hub** (cutting `desktop` observation latency to `3–9 ms` per call instead of cold CLI spawns — we already verified this works!).
3. **Keep `tools/computer-use-linux/` archived locally only if we later want to test Option D** (specifically for `drag` or `kitty`/`tmux` remote control or after opting into `org.a11y.Status.IsEnabled=true`). Otherwise it can be removed cleanly whenever desired.
4. **Do NOT use desktop AT-SPI as the primary browser automation engine.** Move to **Milestone C** (General-Purpose Agent Loop + Async Task Runner) and **Milestone D** (isolated `playwright-mcp` for arbitrary web workflows).

---

## 8. Cleanup Verification

- Benchmark workspace `9` GTK window (`0x5639d4c7dc70`, PID `253040`) closed and verified gone.
- Disposable Helium benchmark window (`0x5639d48df090`) and `/tmp/jarvis-bench-*` temp directory removed.
- Orphaned `computer-use-linux-indicator` (PID `253056`) terminated and verified gone.
- Active workspace restored to `1`; user windows untouched (`Spotify` on `special:music`, `VS Code` on `2`, `Helium` on `1`).
