"""Executable entry point: `python3 -m src.main`."""

from __future__ import annotations

from src.interfaces.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
