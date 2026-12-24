#!/usr/bin/env fish
# launch-hud.fish — Starts the J.A.R.V.I.S. Unix-socket IPC bridge + Quickshell HUD.
# Never modifies Hyprland, Caelestia, PATH, or startup entries.

set -l script_dir (realpath (status dirname))
set -l project_root (realpath "$script_dir/../..")
set -l sock_path "$XDG_RUNTIME_DIR/jarvis-hud.sock"
if test -z "$XDG_RUNTIME_DIR"
    set sock_path "$project_root/config/jarvis-hud.sock"
end

if not type -q quickshell
    echo "Error: quickshell not found." >&2
    exit 1
end

cd "$project_root"
set -x JARVIS_HUD_SOCKET "$sock_path"

# Refuse to launch a duplicate instance if a live server already owns the socket.
# Never kill existing processes automatically.
set -l existing_pid (python3 -c '
import sys
from src.ui.bridge import probe_existing_server
res = probe_existing_server(sys.argv[1], timeout=0.4)
if res is not None:
    print(res.get("server_pid", "unknown"))
' "$sock_path" 2>/dev/null)

if test -n "$existing_pid"
    echo "Error: Another J.A.R.V.I.S. HUD server (pid=$existing_pid) is already running on $sock_path." >&2
    echo "Stop that instance cleanly or run: python3 -m src.interfaces.voice_diag" >&2
    exit 1
end

set -l py_bin python3
if test -x "$project_root/tools/voice/bin/python"
    set py_bin "$project_root/tools/voice/bin/python"
end

set -l mic_flag --enable-mic
if contains -- --no-mic $argv
    set mic_flag
end

echo "Starting J.A.R.V.I.S. HUD IPC server on $sock_path (using $py_bin) ..."
$py_bin -m src.interfaces.hud_server --socket "$sock_path" $mic_flag $argv &
set -g __jarvis_server_pid $last_pid

function __jarvis_cleanup --on-process-exit $fish_pid
    if set -q __jarvis_server_pid; and kill -0 $__jarvis_server_pid 2>/dev/null
        kill -TERM $__jarvis_server_pid 2>/dev/null
        for _ in (seq 1 30)
            if not kill -0 $__jarvis_server_pid 2>/dev/null
                break
            end
            sleep 0.1
        end
        if kill -0 $__jarvis_server_pid 2>/dev/null
            kill -KILL $__jarvis_server_pid 2>/dev/null
        end
    end
end

# Wait specifically for OUR server PID to answer ping (never trust a stale socket file).
set -l ready 0
for i in (seq 1 80)
    if not kill -0 $__jarvis_server_pid 2>/dev/null
        echo "Error: HUD IPC server (pid=$__jarvis_server_pid) exited early." >&2
        exit 1
    end
    set -l ping_pid (python3 -c '
import sys
from src.ui.bridge import probe_existing_server
res = probe_existing_server(sys.argv[1], timeout=0.25)
if res is not None and str(res.get("server_pid", "")) == sys.argv[2]:
    print(res["server_pid"])
' "$sock_path" "$__jarvis_server_pid" 2>/dev/null)
    if test "$ping_pid" = "$__jarvis_server_pid"
        set ready 1
        break
    end
    sleep 0.1
end

if test $ready -ne 1
    echo "Error: Timed out waiting for HUD IPC server (pid=$__jarvis_server_pid) on $sock_path." >&2
    __jarvis_cleanup
    exit 1
end

echo "Starting Quickshell HUD (Ctrl+C to stop both) ..."
quickshell -p "$script_dir"
set -l qs_rc $status

__jarvis_cleanup
exit $qs_rc
