"""Multi-channel notification router with quiet hours, cooldowns, and grouping."""

from __future__ import annotations

import logging
import sys
import uuid
from datetime import datetime
from typing import Any, Callable, Protocol

from .models import EventSeverity, MonitorEvent, NotificationRecord, severity_rank, utc_now_iso
from .store import MonitorStore

logger = logging.getLogger(__name__)


class NotificationChannel(Protocol):
    name: str

    def deliver(self, notification: NotificationRecord, event: MonitorEvent) -> bool:
        ...


class CliNotificationChannel:
    """Outputs concise notifications to a stream/callback (never claims actions occurred)."""

    name = "cli"

    def __init__(self, output_fn: Callable[[str], None] | None = None) -> None:
        self._output = output_fn or (lambda msg: print(msg, file=sys.stderr, flush=True))

    def deliver(self, notification: NotificationRecord, event: MonitorEvent) -> bool:
        tag = notification.severity.upper()
        self._output(f"[NOTIFY:{tag}] {notification.title} — {notification.body}")
        return True


class HudNotificationChannel:
    """Emits structured notifications to connected Quickshell HUD clients."""

    name = "hud"

    def __init__(self, emit_fn: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._emit = emit_fn

    def set_emit(self, emit_fn: Callable[[dict[str, Any]], None] | None) -> None:
        self._emit = emit_fn

    def deliver(self, notification: NotificationRecord, event: MonitorEvent) -> bool:
        if self._emit is None:
            return False
        try:
            self._emit({**notification.to_dict(), "event_type": event.event_type, "source_ref": event.source_ref})
            return True
        except Exception as exc:
            logger.warning("HUD notification delivery error: %s", exc)
            return False


class VoiceNotificationChannel:
    """Routes optional spoken alerts through the existing voice pipeline when idle."""

    name = "voice"

    def __init__(
        self,
        speak_fn: Callable[[str], None] | None = None,
        *,
        is_busy_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._speak = speak_fn
        self._is_busy = is_busy_fn

    def set_callbacks(
        self,
        speak_fn: Callable[[str], None] | None,
        *,
        is_busy_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._speak = speak_fn
        if is_busy_fn is not None:
            self._is_busy = is_busy_fn

    def deliver(self, notification: NotificationRecord, event: MonitorEvent) -> bool:
        if self._speak is None:
            return False
        if self._is_busy is not None and self._is_busy() and notification.severity != EventSeverity.CRITICAL.value:
            return False
        try:
            prefix = "Critical alert: " if notification.severity == EventSeverity.CRITICAL.value else ""
            self._speak(f"{prefix}{notification.title}.")
            return True
        except Exception as exc:
            logger.warning("Voice notification delivery error: %s", exc)
            return False


def _in_quiet_hours(now_local: datetime, start_hhmm: str, end_hhmm: str) -> bool:
    if not start_hhmm or not end_hhmm or ":" not in start_hhmm or ":" not in end_hhmm:
        return False
    try:
        sh, sm = (int(x) for x in start_hhmm.split(":", 1))
        eh, em = (int(x) for x in end_hhmm.split(":", 1))
    except ValueError:
        return False
    cur_m = now_local.hour * 60 + now_local.minute
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


class NotificationRouter:
    """Evaluates quiet hours, severity, cooldowns, grouping, and conversation state."""

    def __init__(
        self,
        store: MonitorStore,
        channels: list[NotificationChannel] | None = None,
        *,
        is_conversation_active_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.store = store
        self._channels: dict[str, NotificationChannel] = {c.name: c for c in (channels or [])}
        self._is_convo_active = is_conversation_active_fn

    def register_channel(self, channel: NotificationChannel) -> None:
        self._channels[channel.name] = channel

    def route(
        self,
        event: MonitorEvent,
        *,
        monitor_policy: dict[str, Any] | None = None,
        now_local: datetime | None = None,
    ) -> NotificationRecord:
        prefs = self.store.get_notification_prefs()
        pol = monitor_policy or {}
        now_dt = now_local or datetime.now().astimezone()
        now_ts = utc_now_iso()

        min_sev = str(pol.get("min_severity") or prefs.get("min_severity") or "info").lower()
        cooldown_s = int(pol.get("cooldown_seconds", prefs.get("cooldown_seconds", 300)))
        group_win_s = int(pol.get("group_window_seconds", prefs.get("group_window_seconds", 60)))
        enabled_chs = list(pol.get("channels") or prefs.get("enabled_channels") or ["hud", "cli"])
        group_key = f"{event.monitor_id}:{event.event_type}"

        suppressed_reason: str | None = None
        if severity_rank(event.severity) < severity_rank(min_sev):
            suppressed_reason = f"below_min_severity({min_sev})"
        elif _in_quiet_hours(now_dt, prefs.get("quiet_hours_start", ""), prefs.get("quiet_hours_end", "")):
            if not (event.severity == EventSeverity.CRITICAL.value and prefs.get("allow_critical_in_quiet", True)):
                suppressed_reason = "quiet_hours"

        prev_notif = self.store.last_notification_for_group(group_key)
        group_count = 1
        if suppressed_reason is None and prev_notif is not None and cooldown_s > 0:
            try:
                prev_dt = datetime.fromisoformat(prev_notif.timestamp.replace("Z", "+00:00"))
                age_s = (now_dt.astimezone(prev_dt.tzinfo) - prev_dt).total_seconds()
                if age_s < cooldown_s:
                    suppressed_reason = f"cooldown({int(cooldown_s - age_s)}s remaining)"
                    group_count = prev_notif.group_count + 1
                elif age_s < group_win_s:
                    group_count = prev_notif.group_count + 1
            except ValueError:
                pass

        # Avoid interrupting active conversation for non-critical voice alerts.
        target_channels: list[str] = []
        convo_active = bool(self._is_convo_active and self._is_convo_active())
        for cname in enabled_chs:
            if cname == "voice" and convo_active and event.severity != EventSeverity.CRITICAL.value:
                continue
            if cname in self._channels:
                target_channels.append(cname)

        title = event.summary[:120]
        # Honest wording: clearly states this is an observation notification, not an executed action.
        body = f"[{event.source}] {event.evidence[:240]}" if event.evidence else f"Detected change on {event.resource} (observation only)."
        if group_count > 1:
            body += f" ({group_count} similar events grouped.)"

        nid = f"ntf-{uuid.uuid4().hex[:8]}"
        delivered_chs: list[str] = []
        if suppressed_reason is None:
            provisional = NotificationRecord(
                notification_id=nid,
                event_id=event.event_id,
                monitor_id=event.monitor_id,
                severity=event.severity,
                title=title,
                body=body,
                channels=tuple(target_channels),
                delivered=False,
                suppressed_reason=None,
                group_key=group_key,
                group_count=group_count,
                timestamp=now_ts,
            )
            for cname in target_channels:
                if self._channels[cname].deliver(provisional, event):
                    delivered_chs.append(cname)

        rec = NotificationRecord(
            notification_id=nid,
            event_id=event.event_id,
            monitor_id=event.monitor_id,
            severity=event.severity,
            title=title,
            body=body,
            channels=tuple(delivered_chs if suppressed_reason is None else target_channels),
            delivered=bool(suppressed_reason is None and delivered_chs),
            suppressed_reason=suppressed_reason,
            group_key=group_key,
            group_count=group_count,
            timestamp=now_ts,
        )
        self.store.record_notification(rec)
        return rec
