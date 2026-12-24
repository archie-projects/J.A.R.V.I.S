"""Safe, read-only diagnostic command for J.A.R.V.I.S. server & microphone ownership.

Inspects live processes, Unix-socket lock state, IPC voice diagnostics, and
PipeWire source/stream routing WITHOUT killing any process or changing any
system audio configuration.

Usage:
  python3 -m src.interfaces.voice_diag [--json] [--socket PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
from pathlib import Path
from typing import Any, Sequence

from src.ui.bridge import default_socket_path
from src.voice.devices import is_virtual_source, list_audio_devices, select_physical_input_device
from src.voice.models import AudioDeviceError


def _is_pw_record_process(comm: str, args: str) -> bool:
    if comm == "pw-record":
        return True
    tokens = args.split()
    if not tokens:
        return False
    return os.path.basename(tokens[0]) == "pw-record"


def _list_jarvis_processes() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hud_procs: list[dict[str, Any]] = []
    rec_procs: list[dict[str, Any]] = []
    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid,ppid,etime,pcpu,rss,comm,args"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return hud_procs, rec_procs

    if proc.returncode != 0:
        return hud_procs, rec_procs

    my_pid = os.getpid()
    for line in proc.stdout.splitlines()[1:]:
        parts = line.strip().split(None, 6)
        if len(parts) < 7:
            continue
        pid_s, ppid_s, etime, pcpu, rss_s, comm, args = parts
        try:
            pid = int(pid_s)
            ppid = int(ppid_s)
            rss_mb = round(int(rss_s) / 1024.0, 1)
        except ValueError:
            continue
        if pid == my_pid:
            continue
        if "src.interfaces.hud_server" in args:
            hud_procs.append({"pid": pid, "ppid": ppid, "etime": etime, "cpu": pcpu, "rss_mb": rss_mb, "cmd": args})
        elif _is_pw_record_process(comm, args):
            rec_procs.append({"pid": pid, "ppid": ppid, "etime": etime, "cpu": pcpu, "rss_mb": rss_mb, "cmd": args})
    return hud_procs, rec_procs


def _probe_socket_diagnostics(socket_path: Path) -> dict[str, Any]:
    if not socket_path.exists():
        return {"reachable": False, "reason": "socket_missing"}
    if socket_path.is_symlink():
        return {"reachable": False, "reason": "socket_is_symlink"}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.5)
            sock.connect(str(socket_path))
            sock.sendall(b'{"type":"get_voice_diagnostics","id":"diag"}\n')
            buf = bytearray()
            while len(buf) < 131_072:
                try:
                    chunk = sock.recv(8192)
                except socket.timeout:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                lines = bytes(buf).splitlines()
                parsed: list[dict[str, Any]] = []
                for ln in lines:
                    try:
                        parsed.append(json.loads(ln.decode("utf-8")))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                for msg in parsed:
                    if msg.get("type") == "voice_diagnostics":
                        return {"reachable": True, "diagnostics": msg}
                for msg in parsed:
                    if msg.get("type") == "error" and "get_voice_diagnostics" in str(msg.get("error", "")):
                        snap = next((m for m in parsed if m.get("type") == "state_snapshot"), {})
                        return {
                            "reachable": True,
                            "legacy_server": True,
                            "voice": snap.get("voice", {}),
                        }
            return {"reachable": True, "diagnostics": None}
    except OSError as exc:
        return {"reachable": False, "reason": str(exc)}


def _inspect_pw_record_routes() -> list[dict[str, str]]:
    try:
        proc = subprocess.run(
            ["pactl", "list", "source-outputs"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []

    routes: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for raw in proc.stdout.splitlines():
        line = raw.strip()
        if line.startswith("Source Output #"):
            if cur.get("app") == "pw-record":
                routes.append(cur)
            cur = {"id": line.split("#", 1)[1].strip()}
        elif line.startswith("Source:"):
            cur["source_id"] = line.split(":", 1)[1].strip()
        elif line.startswith("Sample Specification:"):
            cur["sample_spec"] = line.split(":", 1)[1].strip()
        elif line.startswith('application.name = '):
            cur["app"] = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("Mute:"):
            cur["mute"] = line.split(":", 1)[1].strip()
    if cur.get("app") == "pw-record":
        routes.append(cur)
    return routes


def evaluate_warnings(
    *,
    hud_procs: list[dict[str, Any]],
    rec_procs: list[dict[str, Any]],
    sock_info: dict[str, Any],
    inputs: list[dict[str, Any]],
    routes: list[dict[str, str]],
) -> list[str]:
    """Compute actionable diagnostic warnings from collected read-only facts."""
    warnings: list[str] = []
    hud_pids = {p["pid"] for p in hud_procs}

    if len(hud_procs) > 1:
        warnings.append(
            f"Multiple hud_server instances running ({len(hud_procs)}): {sorted(hud_pids)}. "
            "Stop stale instances manually before launching a fresh server."
        )

    for rp in rec_procs:
        if rp["ppid"] not in hud_pids:
            warnings.append(
                f"pw-record pid={rp['pid']} is not owned by any active hud_server (ppid={rp['ppid']})."
            )

    diag = sock_info.get("diagnostics") or {}
    active_pid = diag.get("server_pid")
    if active_pid is not None:
        for rp in rec_procs:
            if rp["ppid"] != active_pid:
                warnings.append(
                    f"pw-record pid={rp['pid']} belongs to pid={rp['ppid']}, "
                    f"not the socket owner pid={active_pid}."
                )
        capture = diag.get("capture") or {}
        if diag.get("mic_enabled") and not capture.get("capture_active"):
            warnings.append(
                f"Active server pid={active_pid} reports mic_enabled=true but capture_active=false."
            )

    src_by_id = {d["id"]: d for d in inputs}
    for rt in routes:
        src = src_by_id.get(rt.get("source_id", ""))
        if src and src.get("is_virtual"):
            warnings.append(
                f"pw-record stream #{rt.get('id')} is routed to virtual source '{src['name']}' "
                "instead of a physical microphone."
            )
    return warnings


def collect_diagnostics(socket_path: Path | None = None) -> dict[str, Any]:
    sock_path = Path(socket_path) if socket_path else default_socket_path()
    lock_path = sock_path.with_name(f"{sock_path.name}.lock")
    hud_procs, rec_procs = _list_jarvis_processes()
    sock_info = _probe_socket_diagnostics(sock_path)

    inputs_list: list[dict[str, Any]] = []
    recommended_mic = ""
    audio_error = ""
    try:
        inputs, _ = list_audio_devices(include_monitors=False)
        chosen = select_physical_input_device(inputs, "")
        recommended_mic = chosen.name if chosen else ""
        inputs_list = [
            {
                "id": d.id,
                "name": d.name,
                "is_default": d.is_default,
                "is_virtual": is_virtual_source(d),
                "sample_spec": d.sample_spec,
                "state": d.state,
            }
            for d in inputs
        ]
    except AudioDeviceError as exc:
        audio_error = str(exc)

    routes = _inspect_pw_record_routes()
    warnings = evaluate_warnings(
        hud_procs=hud_procs,
        rec_procs=rec_procs,
        sock_info=sock_info,
        inputs=inputs_list,
        routes=routes,
    )

    return {
        "socket_path": str(sock_path),
        "lock_exists": lock_path.exists(),
        "hud_servers": hud_procs,
        "pw_record_processes": rec_procs,
        "socket": sock_info,
        "recommended_physical_mic": recommended_mic,
        "audio_inputs": inputs_list,
        "audio_error": audio_error,
        "pw_record_routes": routes,
        "warnings": warnings,
    }


def _format_human(report: dict[str, Any]) -> str:
    lines = ["=== J.A.R.V.I.S. Voice & Server Ownership Diagnostic (Read-Only) ==="]
    lines.append(f"Socket: {report['socket_path']} (lockfile present: {report['lock_exists']})")
    lines.append(f"Recommended physical mic: {report['recommended_physical_mic'] or '<none>'}")
    if report["audio_error"]:
        lines.append(f"Audio discovery error: {report['audio_error']}")

    lines.append(f"\nHUD servers ({len(report['hud_servers'])}):")
    for p in report["hud_servers"]:
        lines.append(f"  pid={p['pid']} ppid={p['ppid']} etime={p['etime']} cpu={p['cpu']}% rss={p['rss_mb']}MB")

    lines.append(f"\npw-record processes ({len(report['pw_record_processes'])}):")
    for p in report["pw_record_processes"]:
        lines.append(f"  pid={p['pid']} ppid={p['ppid']} etime={p['etime']} cmd={p['cmd']}")

    lines.append("\nActive socket probe:")
    sock = report["socket"]
    if not sock.get("reachable"):
        lines.append(f"  unreachable ({sock.get('reason', 'unknown')})")
    elif sock.get("diagnostics"):
        d = sock["diagnostics"]
        cap = d.get("capture") or {}
        lines.append(
            f"  server_pid={d.get('server_pid')} engine={d.get('engine')} "
            f"mic_enabled={d.get('mic_enabled')} wake_active={d.get('wake_active')}"
        )
        lines.append(
            f"  selected_device={cap.get('selected_device')} capture_active={cap.get('capture_active')} "
            f"capture_pid={cap.get('capture_pid')} rms={cap.get('last_rms')} "
            f"peak={cap.get('last_peak')} wake_score={cap.get('last_wake_score')}"
        )
        if cap.get("last_error"):
            lines.append(f"  last_error={cap['last_error']}")
    else:
        lines.append(f"  reachable (legacy server: {bool(sock.get('legacy_server'))})")

    lines.append(f"\nPipeWire capture routes ({len(report['pw_record_routes'])}):")
    src_by_id = {d["id"]: d["name"] for d in report["audio_inputs"]}
    for rt in report["pw_record_routes"]:
        sid = rt.get("source_id", "")
        sname = src_by_id.get(sid, f"id:{sid}")
        lines.append(f"  stream #{rt.get('id')} -> {sname} ({rt.get('sample_spec', '')}, mute={rt.get('mute', '?')})")

    if report["warnings"]:
        lines.append("\nWARNINGS:")
        for w in report["warnings"]:
            lines.append(f"  ! {w}")
    else:
        lines.append("\nStatus: OK (no ownership or routing warnings detected)")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only J.A.R.V.I.S. server & microphone diagnostic.")
    ap.add_argument("--socket", default=None, help="Unix socket path override.")
    ap.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = ap.parse_args(argv)

    report = collect_diagnostics(Path(args.socket) if args.socket else None)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
