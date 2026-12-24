"""J.A.R.V.I.S. Phase G1 provider-independent Application Registry."""

from .launcher import open_app
from .models import AppEntry, OpenAppOutcome
from .parser import (
    build_launch_argv,
    parse_desktop_file,
    parse_exec_template,
    resolve_executable,
    validate_http_url,
)
from .registry import AppRegistry, default_desktop_dirs

__all__ = [
    "AppEntry",
    "AppRegistry",
    "OpenAppOutcome",
    "build_launch_argv",
    "default_desktop_dirs",
    "open_app",
    "parse_desktop_file",
    "parse_exec_template",
    "resolve_executable",
    "validate_http_url",
]
