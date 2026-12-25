"""Proactive intelligence, event-driven monitoring, and notification subsystem."""

from .adapters import (
    FilesystemMonitorAdapter,
    MonitorAdapter,
    SystemHealthAdapter,
    TaskHealthAdapter,
    WebMonitorAdapter,
    default_adapters,
)
from .engine import MonitorEngine
from .models import (
    AdapterResult,
    EventSeverity,
    MonitorDefinition,
    MonitorEvent,
    MonitorStatus,
    MonitorType,
    NotificationRecord,
    severity_rank,
)
from .notifications import (
    CliNotificationChannel,
    HudNotificationChannel,
    NotificationChannel,
    NotificationRouter,
    VoiceNotificationChannel,
)
from .store import DEFAULT_MONITORS_DB_PATH, MonitorStore
from .tools import register_monitor_tools

__all__ = [
    "AdapterResult",
    "CliNotificationChannel",
    "DEFAULT_MONITORS_DB_PATH",
    "EventSeverity",
    "FilesystemMonitorAdapter",
    "HudNotificationChannel",
    "MonitorAdapter",
    "MonitorDefinition",
    "MonitorEngine",
    "MonitorEvent",
    "MonitorStatus",
    "MonitorStore",
    "MonitorType",
    "NotificationChannel",
    "NotificationRecord",
    "NotificationRouter",
    "SystemHealthAdapter",
    "TaskHealthAdapter",
    "VoiceNotificationChannel",
    "WebMonitorAdapter",
    "default_adapters",
    "register_monitor_tools",
    "severity_rank",
]
