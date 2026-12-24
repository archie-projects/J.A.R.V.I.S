"""Safe read-only Linux system inspection tools (never dumps secrets or raw env)."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

from src.audit import redact_audit_text


def _run_ro(argv: list[str], *, timeout: float = 5.0) -> tuple[bool, str]:
    exe = shutil.which(argv[0])
    if not exe:
        return False, f"{argv[0]} not installed"
    try:
        p = subprocess.run([exe, *argv[1:]], capture_output=True, text=True, timeout=timeout, shell=False)
        if p.returncode != 0:
            return False, (p.stderr.strip() or f"exit {p.returncode}")
        return True, p.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def _read_os_release() -> dict[str, str]:
    info: dict[str, str] = {}
    p = Path("/etc/os-release")
    if not p.is_file():
        return info
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        k, v = line.split("=", 1)
        info[k.strip()] = v.strip().strip('"')
    return {
        "name": info.get("PRETTY_NAME") or info.get("NAME") or "Linux",
        "id": info.get("ID") or "linux",
        "version": info.get("VERSION_ID") or info.get("BUILD_ID") or "",
    }


def _read_cpu_info() -> dict[str, Any]:
    model = platform.processor() or ""
    p = Path("/proc/cpuinfo")
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = []
    return {"model": model or "unknown", "logical_cores": os.cpu_count() or 0, "load_avg": load}


def _read_mem_info() -> dict[str, Any]:
    vals: dict[str, int] = {}
    p = Path("/proc/meminfo")
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                vals[parts[0].rstrip(":")] = int(parts[1])
    total_kb = vals.get("MemTotal", 0)
    avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
    swap_total_kb = vals.get("SwapTotal", 0)
    swap_free_kb = vals.get("SwapFree", 0)
    return {
        "total_gib": round(total_kb / (1024 * 1024), 2),
        "available_gib": round(avail_kb / (1024 * 1024), 2),
        "used_gib": round(max(0, total_kb - avail_kb) / (1024 * 1024), 2),
        "swap_total_gib": round(swap_total_kb / (1024 * 1024), 2),
        "swap_used_gib": round(max(0, swap_total_kb - swap_free_kb) / (1024 * 1024), 2),
    }


def _read_gpu_info() -> list[dict[str, Any]]:
    ok, out = _run_ro(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free,temperature.gpu,driver_version",
            "--format=csv,noheader,nounits",
        ]
    )
    if not ok:
        return []
    gpus: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) >= 6:
            gpus.append({
                "name": parts[0],
                "vram_total_mib": parts[1],
                "vram_used_mib": parts[2],
                "vram_free_mib": parts[3],
                "temp_c": parts[4],
                "driver": parts[5],
            })
    return gpus


def sys_overview() -> dict[str, Any]:
    """Return read-only OS, kernel, CPU, RAM, GPU, uptime, and desktop summary."""
    uptime_s = None
    up_p = Path("/proc/uptime")
    if up_p.is_file():
        try:
            uptime_s = round(float(up_p.read_text().split()[0]), 1)
        except (ValueError, IndexError, OSError):
            uptime_s = None
    return {
        "ok": True,
        "os": _read_os_release(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "hostname": platform.node(),
        "uptime_seconds": uptime_s,
        "cpu": _read_cpu_info(),
        "memory": _read_mem_info(),
        "gpus": _read_gpu_info(),
        "desktop": {
            "xdg_current_desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "xdg_session_type": os.environ.get("XDG_SESSION_TYPE", ""),
            "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        },
        "verified": True,
    }


def sys_storage() -> dict[str, Any]:
    """Return disk space for key mounts and block device summary."""
    mounts: list[dict[str, Any]] = []
    for m in ("/", str(Path.home()), "/tmp"):
        if not Path(m).exists():
            continue
        du = shutil.disk_usage(m)
        mounts.append({
            "mount": m,
            "total_gib": round(du.total / (1024 ** 3), 2),
            "used_gib": round(du.used / (1024 ** 3), 2),
            "free_gib": round(du.free / (1024 ** 3), 2),
            "used_pct": round((du.used / du.total) * 100.0, 1) if du.total else 0.0,
        })
    block_devices: list[dict[str, Any]] = []
    ok, out = _run_ro(["lsblk", "-J", "-o", "NAME,SIZE,TYPE,MOUNTPOINT,FSTYPE"])
    if ok:
        try:
            data = json.loads(out)
            block_devices = list(data.get("blockdevices") or [])
        except json.JSONDecodeError:
            pass
    return {"ok": True, "mounts": mounts, "block_devices": block_devices, "verified": True}


def sys_processes(*, limit: int = 25, secrets: tuple[str, ...] = ()) -> dict[str, Any]:
    """Return top CPU/memory processes with command arguments redacted."""
    cap = max(1, min(100, int(limit)))
    ok, out = _run_ro(["ps", "-eo", "pid,comm,%cpu,%mem,rss", "--sort=-%mem"])
    if not ok:
        return {"ok": False, "error": out}
    procs: list[dict[str, Any]] = []
    for line in out.splitlines()[1 : cap + 1]:
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        try:
            procs.append({
                "pid": int(parts[0]),
                "comm": redact_audit_text(parts[1], extra_secrets=secrets),
                "cpu_pct": float(parts[2]),
                "mem_pct": float(parts[3]),
                "rss_mib": round(int(parts[4]) / 1024.0, 1),
            })
        except ValueError:
            continue
    return {"ok": True, "count": len(procs), "processes": procs, "verified": True}


def sys_network() -> dict[str, Any]:
    """Return network interfaces, IP addresses, and link states (no credentials)."""
    ok, out = _run_ro(["ip", "-j", "addr"])
    if not ok:
        return {"ok": False, "error": out}
    try:
        raw = json.loads(out)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": str(exc)}
    ifaces: list[dict[str, Any]] = []
    for item in raw:
        addrs = [
            f"{a.get('local')}/{a.get('prefixlen')}"
            for a in (item.get("addr_info") or [])
            if a.get("local")
        ]
        ifaces.append({
            "name": item.get("ifname"),
            "state": item.get("operstate"),
            "addresses": addrs,
        })
    return {"ok": True, "interfaces": ifaces, "verified": True}


def sys_audio() -> dict[str, Any]:
    """Return PipeWire/PulseAudio sinks, sources, and default devices."""
    ok_d, def_sink = _run_ro(["pactl", "get-default-sink"])
    ok_s, def_src = _run_ro(["pactl", "get-default-source"])
    ok_l_s, sinks_out = _run_ro(["pactl", "list", "short", "sinks"])
    ok_l_i, srcs_out = _run_ro(["pactl", "list", "short", "sources"])

    def _parse_short(txt: str) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        for line in txt.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                items.append({"id": parts[0], "name": parts[1], "state": parts[4] if len(parts) > 4 else ""})
        return items

    if not (ok_d or ok_s or ok_l_s or ok_l_i):
        return {"ok": False, "error": "Audio inspection unavailable (pactl failed)."}
    return {
        "ok": True,
        "default_sink": def_sink.strip() if ok_d else "",
        "default_source": def_src.strip() if ok_s else "",
        "sinks": _parse_short(sinks_out) if ok_l_s else [],
        "sources": _parse_short(srcs_out) if ok_l_i else [],
        "verified": True,
    }


def sys_display() -> dict[str, Any]:
    """Return Hyprland monitor layout and active workspace when available."""
    ok_m, mons_out = _run_ro(["hyprctl", "-j", "monitors"])
    ok_w, ws_out = _run_ro(["hyprctl", "-j", "activeworkspace"])
    if not ok_m:
        return {"ok": False, "error": mons_out}
    try:
        mons = json.loads(mons_out)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": str(exc)}
    ws = json.loads(ws_out) if ok_w else {}
    return {
        "ok": True,
        "monitors": [
            {
                "name": m.get("name"),
                "width": m.get("width"),
                "height": m.get("height"),
                "refresh_rate": m.get("refreshRate"),
                "scale": m.get("scale"),
                "focused": m.get("focused"),
            }
            for m in mons
        ],
        "active_workspace": {"id": ws.get("id"), "name": ws.get("name")} if isinstance(ws, dict) else {},
        "verified": True,
    }


def sys_apps_summary() -> dict[str, Any]:
    """Return count and sample of installed desktop applications from AppRegistry."""
    from src.apps import AppRegistry

    reg = AppRegistry()
    visible = reg.list_apps(limit=200)
    return {
        "ok": True,
        "total_desktop_entries": len(reg._apps),
        "visible_available_count": len(visible),
        "sample_apps": [a.name for a in visible[:25]],
        "verified": True,
    }
