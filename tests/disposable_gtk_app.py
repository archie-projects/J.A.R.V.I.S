#!/usr/bin/env python3
"""Disposable GTK 3 test window for non-disruptive Hypruse verification.

Records accessibility clicks, text edits, keyboard shortcuts, scroll events,
and pointer clicks to a JSON log file passed as argv[1] (defaults to stdout).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import gi

gi.require_version("Atk", "1.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Atk, Gdk, Gtk  # noqa: E402


class TestWindow(Gtk.Window):
    def __init__(self, log_path: Path | None) -> None:
        super().__init__(title="JARVIS-PhaseC-Test-App")
        self.set_default_size(520, 420)
        self.log_path = log_path
        self.events: list[dict[str, object]] = []
        self.count = 0
        self.shortcuts = 0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.set_margin_top(12)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)
        self.add(root)

        self.status_label = Gtk.Label(label="Count: 0 | Shortcuts: 0 | Scroll: 0")
        self.status_label.set_xalign(0.0)
        root.pack_start(self.status_label, False, False, 0)

        self.button = Gtk.Button(label="Increment Counter")
        self.button.connect("clicked", self._on_button_clicked)
        self.button.connect("button-press-event", self._on_button_press)
        root.pack_start(self.button, False, False, 0)

        self.check = Gtk.CheckButton(label="Enable Test Mode")
        self.check.connect("toggled", self._on_toggled)
        root.pack_start(self.check, False, False, 0)

        entry_label = Gtk.Label(label="Test Entry")
        entry_label.set_xalign(0.0)
        root.pack_start(entry_label, False, False, 0)

        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Type here...")
        atk = self.entry.get_accessible()
        if atk is not None:
            atk.set_name("Test Entry")
            atk.set_role(Atk.Role.TEXT)
        self.entry.connect("changed", self._on_entry_changed)
        root.pack_start(self.entry, False, False, 0)

        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.set_vexpand(True)
        listbox = Gtk.ListBox()
        for i in range(60):
            row_label = Gtk.Label(label=f"Scrollable Item {i:02d}")
            row_label.set_xalign(0.0)
            row_label.set_margin_top(4)
            row_label.set_margin_bottom(4)
            listbox.add(row_label)
        self.scrolled.add(listbox)
        self.scrolled.get_vadjustment().connect("value-changed", self._on_scroll)
        root.pack_start(self.scrolled, True, True, 0)

        self.connect("key-press-event", self._on_key_press)
        self.connect("destroy", Gtk.main_quit)
        self._record("window_ready", title="JARVIS-PhaseC-Test-App")

    def _update_status(self) -> None:
        v = round(self.scrolled.get_vadjustment().get_value(), 1)
        self.status_label.set_text(
            f"Count: {self.count} | Shortcuts: {self.shortcuts} | Scroll: {v}"
        )

    def _record(self, event: str, **data: object) -> None:
        entry = {"ts": round(time.time(), 3), "event": event, **data}
        self.events.append(entry)
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.log_path.write_text(json.dumps(self.events, indent=2) + "\n")
        else:
            print(json.dumps(entry), flush=True)

    def _on_button_clicked(self, _widget: Gtk.Button) -> None:
        self.count += 1
        self._update_status()
        self._record("button_clicked", count=self.count)

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        self._record("pointer_press", button=int(event.button), type=str(event.type.value_nick))
        return False

    def _on_toggled(self, widget: Gtk.CheckButton) -> None:
        self._record("check_toggled", active=bool(widget.get_active()))

    def _on_entry_changed(self, widget: Gtk.Entry) -> None:
        self._record("entry_changed", text=widget.get_text())

    def _on_scroll(self, adj: Gtk.Adjustment) -> None:
        self._update_status()
        self._record("scroll_changed", value=round(adj.get_value(), 2), upper=round(adj.get_upper(), 2))

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        key = Gdk.keyval_name(event.keyval)
        if ctrl and key and key.lower() == "k":
            self.shortcuts += 1
            self._update_status()
            self._record("shortcut_ctrl_k", shortcuts=self.shortcuts)
            return True
        return False


def main() -> None:
    log_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    win = TestWindow(log_path)
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
