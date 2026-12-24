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

set -l py_bin python3
if test -x "$project_root/tools/voice/bin/python"
    set py_bin "$project_root/tools/voice/bin/python"
end

echo "Starting J.A.R.V.I.S. HUD IPC server on $sock_path (using $py_bin) ..."
$py_bin -m src.interfaces.hud_server --socket "$sock_path" $argv &
set -l server_pid $last_pid

for i in (seq 1 50)
    if test -S "$sock_path"
        break
    end
    if not kill -0 $server_pid 2>/dev/null
        echo "Error: HUD IPC server exited early." >&2
        exit 1
    end
    sleep 0.1
end
echo "Starting Quickshell HUD (Ctrl+C to stop both) ..."
quickshell -p "$script_dir"
set -l qs_rc $status

if kill -0 $server_pid 2>/dev/null
    kill $server_pid 2>/dev/null
    wait $server_pid 2>/dev/null
end

exit $qs_rc
