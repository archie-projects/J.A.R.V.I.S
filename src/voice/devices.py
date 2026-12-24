"""Read-only audio input/output device discovery via PipeWire/PulseAudio (`pactl`)."""

from __future__ import annotations

import shutil
import subprocess
from typing import Callable

from .models import AudioDevice, AudioDeviceError

CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5.0, check=False)


def parse_pactl_short(output: str, kind: str, *, default_name: str = "") -> list[AudioDevice]:
    """Parse tab-separated `pactl list short sources|sinks` output."""
    devices: list[AudioDevice] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        dev_id = parts[0].strip()
        name = parts[1].strip()
        backend = parts[2].strip() if len(parts) > 2 else "pipewire"
        sample_spec = parts[3].strip() if len(parts) > 3 else ""
        state = parts[4].strip() if len(parts) > 4 else ""
        is_monitor = kind == "input" and name.endswith(".monitor")
        devices.append(
            AudioDevice(
                id=dev_id,
                name=name,
                kind=kind,
                backend=backend,
                sample_spec=sample_spec,
                state=state,
                is_default=bool(default_name and name == default_name),
                is_monitor=is_monitor,
            )
        )
    return devices


def _get_default_name(kind: str, runner: CommandRunner) -> str:
    sub = "get-default-source" if kind == "input" else "get-default-sink"
    proc = runner(["pactl", sub])
    if proc.returncode == 0:
        return proc.stdout.strip()
    return ""


def list_audio_devices(
    *,
    include_monitors: bool = False,
    runner: CommandRunner | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[list[AudioDevice], list[AudioDevice]]:
    """Return `(inputs, outputs)` discovered without modifying audio settings."""
    if which_fn("pactl") is None:
        raise AudioDeviceError(
            "pactl is not available; cannot discover PipeWire/PulseAudio devices."
        )
    run = runner or _default_runner

    default_source = _get_default_name("input", run)
    default_sink = _get_default_name("output", run)

    src_proc = run(["pactl", "list", "short", "sources"])
    if src_proc.returncode != 0:
        raise AudioDeviceError(
            f"Failed to list audio inputs: {src_proc.stderr.strip() or f'exit {src_proc.returncode}'}"
        )
    sink_proc = run(["pactl", "list", "short", "sinks"])
    if sink_proc.returncode != 0:
        raise AudioDeviceError(
            f"Failed to list audio outputs: {sink_proc.stderr.strip() or f'exit {sink_proc.returncode}'}"
        )

    inputs = parse_pactl_short(src_proc.stdout, "input", default_name=default_source)
    if not include_monitors:
        inputs = [d for d in inputs if not d.is_monitor]
    outputs = parse_pactl_short(sink_proc.stdout, "output", default_name=default_sink)
    return inputs, outputs


def resolve_device(devices: list[AudioDevice], selector: str) -> AudioDevice | None:
    """Resolve a device by exact name, numeric id, or case-insensitive substring."""
    if not selector:
        for dev in devices:
            if dev.is_default:
                return dev
        return devices[0] if devices else None

    needle = selector.strip().lower()
    for dev in devices:
        if dev.name.lower() == needle or dev.id == selector.strip():
            return dev
    for dev in devices:
        if needle in dev.name.lower():
            return dev
    return None


_VIRTUAL_SOURCE_MARKERS = (
    ".monitor",
    "easyeffects",
    "echo_cancel",
    "echo-cancel",
    "null_source",
    "virtual",
    "loopback",
)


def is_virtual_source(device: AudioDevice) -> bool:
    """Return True for monitor or virtual/processing sources such as EasyEffects."""
    if device.is_monitor:
        return True
    lower = device.name.lower()
    return any(marker in lower for marker in _VIRTUAL_SOURCE_MARKERS)


def _is_physical_input(device: AudioDevice) -> bool:
    if is_virtual_source(device):
        return False
    lower = device.name.lower()
    return lower.startswith(("alsa_input.", "bluez_input.")) or not device.is_monitor


def select_physical_input_device(
    devices: list[AudioDevice],
    selector: str = "",
) -> AudioDevice | None:
    """Select an input device, strongly preferring physical microphones when unset.

    Always returns the `AudioDevice` whose stable `.name` should be passed to
    `pw-record --target <name>` (never a fragile numeric PipeWire ID).
    When `selector` is explicitly provided, returns that exact match or `None`
    rather than silently switching to another device.
    """
    if selector and selector.strip():
        return resolve_device(devices, selector)

    # 1. Default source if it is genuinely physical (non-monitor, non-virtual).
    for dev in devices:
        if dev.is_default and not is_virtual_source(dev):
            return dev

    # 2. Prefer real ALSA / Bluetooth input sources over virtual sources.
    for dev in devices:
        lower = dev.name.lower()
        if not is_virtual_source(dev) and lower.startswith(("alsa_input.", "bluez_input.")):
            return dev

    # 3. Any non-virtual non-monitor source.
    for dev in devices:
        if _is_physical_input(dev):
            return dev

    # 4. Last resort: explicit default or first available non-monitor source.
    for dev in devices:
        if dev.is_default and not dev.is_monitor:
            return dev
    for dev in devices:
        if not dev.is_monitor:
            return dev
    return None
