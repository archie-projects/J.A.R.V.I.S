"""Read-only Linux system, hardware, audio, network, and desktop awareness."""

from .inspector import (
    sys_apps_summary,
    sys_audio,
    sys_display,
    sys_network,
    sys_overview,
    sys_processes,
    sys_storage,
)

__all__ = [
    "sys_apps_summary",
    "sys_audio",
    "sys_display",
    "sys_network",
    "sys_overview",
    "sys_processes",
    "sys_storage",
]
