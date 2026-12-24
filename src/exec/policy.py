"""Structured risk classifier inspecting commands, args, paths, and shell operators.

Does NOT rely on a simplistic command-name allowlist: inspects shell operators,
pipelines, redirections, subshells, flag hazards (e.g., find -exec/-delete),
protected/sensitive paths, destructive patterns, package managers, service
controls, git mutations, and privilege escalation.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Sequence

from src.files.policy import FilesystemPolicy


class CommandRisk(str, Enum):
    """Risk classification governing execution approval."""

    READ_ONLY = "read_only"  # May run without prompt when free of operators/sensitive paths
    MUTATING = "mutating"  # Requires explicit user approval
    HIGH_RISK = "high_risk"  # Destructive, package, service, script — requires approval
    DENY = "deny"  # Privilege escalation — never runs silently


@dataclass(frozen=True)
class CommandRiskReport:
    risk: CommandRisk
    argv: tuple[str, ...]
    executable: str
    reason: str
    requires_approval: bool
    denied: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "risk": self.risk.value,
            "executable": self.executable,
            "argv": list(self.argv),
            "reason": self.reason,
            "requires_approval": self.requires_approval,
            "denied": self.denied,
        }


_PRIVILEGE_ESCALATION_BINS = frozenset({
    "sudo", "doas", "pkexec", "su", "run0", "sudoedit", "chroot",
})

_PACKAGE_OR_SERVICE_BINS = frozenset({
    "pacman", "yay", "paru", "apt", "apt-get", "dnf", "zypper", "flatpak", "snap",
    "systemctl", "service", "journalctl-rotate", "modprobe", "insmod", "rmmod",
    "usermod", "userdel", "useradd", "groupmod", "passwd", "chpasswd",
    "ufw", "iptables", "nft", "bootctl", "grub-install", "mkfs", "fdisk", "parted", "dd",
})

_DESTRUCTIVE_BINS = frozenset({
    "rm", "rmdir", "shred", "wipefs", "truncate", "kill", "killall", "pkill",
    "reboot", "shutdown", "poweroff", "halt",
})

_MUTATING_BINS = frozenset({
    "cp", "mv", "mkdir", "touch", "ln", "chmod", "chown", "chgrp", "tee",
    "tar", "unzip", "zip", "rsync", "curl", "wget", "python", "python3",
    "node", "npm", "npx", "pip", "uv", "sh", "bash", "fish", "zsh",
})

_READ_ONLY_BINS = frozenset({
    "ls", "pwd", "whoami", "id", "uname", "hostname", "date", "uptime",
    "df", "du", "free", "lscpu", "lsblk", "lsmem", "lspci", "lsusb",
    "ps", "ss", "cat", "head", "tail", "wc", "stat", "file", "which", "echo",
    "rg", "grep", "find", "env", "printenv", "sort", "uniq",
})

_SAFE_GIT_SUBCOMMANDS = frozenset({
    "status", "log", "diff", "show", "rev-parse", "ls-files", "describe", "tag", "branch",
})

_SHELL_OPERATOR_RE = re.compile(r"(\|\||&&|>>|<<|\||;|>|`|\$\(|\n|\r|<)")
_FIND_DANGEROUS_FLAGS = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprintf"})
_DESTRUCTIVE_GIT_FLAGS = frozenset({"-D", "-d", "--delete", "-f", "--force", "-M", "-m"})
_SYSTEM_CONFIG_RE = re.compile(r"(^|/)(etc|boot|usr|var/lib|lib/systemd)(/|$)|\.config/hypr", re.IGNORECASE)


def _check_paths_sensitive(args: Sequence[str], fs_policy: FilesystemPolicy) -> str | None:
    for raw in args:
        if not raw or raw.startswith("-"):
            continue
        if raw.startswith(("http://", "https://")):
            continue
        if _SYSTEM_CONFIG_RE.search(raw) and not raw.startswith("/usr/bin/"):
            # Allow inspecting /etc/os-release explicitly only for read-only tools.
            if raw == "/etc/os-release":
                continue
            return f"References protected system/config path '{raw}'."
        if raw.startswith(("/", "~/", ".")) or "/" in raw:
            expanded = Path(os.path.expanduser(raw))
            sens, reason = fs_policy.is_sensitive_path(expanded)
            if sens:
                return f"References sensitive path '{raw}': {reason}"
    return None


def classify_command(
    command: str | Sequence[str],
    *,
    fs_policy: FilesystemPolicy | None = None,
    allow_shell_operators: bool = False,
) -> CommandRiskReport:
    """Classify a command string or argv sequence by structural risk."""
    policy = fs_policy or FilesystemPolicy()

    if isinstance(command, str):
        raw_str = command.strip()
        if not raw_str:
            return CommandRiskReport(CommandRisk.DENY, (), "", "Empty command refused.", False, True)
        if _SHELL_OPERATOR_RE.search(raw_str) and not allow_shell_operators:
            try:
                toks = tuple(shlex.split(raw_str))
            except ValueError:
                toks = (raw_str,)
            return CommandRiskReport(
                CommandRisk.HIGH_RISK,
                toks,
                os.path.basename(toks[0]).lower() if toks else "",
                "Shell chaining, piping, redirection, or subshell detected; explicit approval required.",
                True,
                False,
            )
        try:
            argv = tuple(shlex.split(raw_str))
        except ValueError as exc:
            return CommandRiskReport(
                CommandRisk.HIGH_RISK,
                (raw_str,),
                "",
                f"Could not safely parse command arguments ({exc}); explicit approval required.",
                True,
                False,
            )
    else:
        argv = tuple(str(x) for x in command)
        if not argv or not argv[0].strip():
            return CommandRiskReport(CommandRisk.DENY, (), "", "Empty command argv refused.", False, True)

    exe_raw = argv[0]
    exe = os.path.basename(exe_raw).lower()
    args = argv[1:]

    # 1. Privilege escalation is always denied outright.
    if exe in _PRIVILEGE_ESCALATION_BINS or any(os.path.basename(a).lower() in _PRIVILEGE_ESCALATION_BINS for a in args):
        return CommandRiskReport(
            CommandRisk.DENY,
            argv,
            exe,
            f"Privilege escalation command '{exe}' is denied.",
            False,
            True,
        )

    # 2. Never dump raw host environment (could expose API keys/tokens).
    if exe in ("env", "printenv"):
        return CommandRiskReport(
            CommandRisk.HIGH_RISK,
            argv,
            exe,
            f"Command '{exe}' may expose secrets from environment variables; approval required.",
            True,
            False,
        )

    # 3. Package managers, service control, disk/user tools.
    if exe in _PACKAGE_OR_SERVICE_BINS:
        return CommandRiskReport(
            CommandRisk.HIGH_RISK,
            argv,
            exe,
            f"System/package/service command '{exe}' requires explicit approval.",
            True,
            False,
        )

    # 4. Destructive commands.
    if exe in _DESTRUCTIVE_BINS:
        return CommandRiskReport(
            CommandRisk.HIGH_RISK,
            argv,
            exe,
            f"Destructive command '{exe}' requires explicit approval.",
            True,
            False,
        )

    # 5. Sensitive/protected path inspection.
    sens_err = _check_paths_sensitive(args, policy)
    if sens_err is not None:
        return CommandRiskReport(CommandRisk.HIGH_RISK, argv, exe, sens_err, True, False)

    # 6. Structured git inspection (allow strictly read-only subcommands).
    if exe == "git":
        if not args:
            return CommandRiskReport(CommandRisk.READ_ONLY, argv, exe, "Read-only git invocation.", False, False)
        sub = args[0].lower()
        rest = args[1:]
        if sub in _SAFE_GIT_SUBCOMMANDS:
            if sub == "branch" and any(r in _DESTRUCTIVE_GIT_FLAGS for r in rest):
                return CommandRiskReport(
                    CommandRisk.MUTATING,
                    argv,
                    exe,
                    "Mutating git branch flags require approval.",
                    True,
                    False,
                )
            if sub == "tag" and rest and rest[0] not in ("-l", "--list"):
                return CommandRiskReport(
                    CommandRisk.MUTATING,
                    argv,
                    exe,
                    "Creating or deleting git tags requires approval.",
                    True,
                    False,
                )
            return CommandRiskReport(CommandRisk.READ_ONLY, argv, exe, f"Read-only git '{sub}'.", False, False)
        return CommandRiskReport(
            CommandRisk.MUTATING,
            argv,
            exe,
            f"Mutating git subcommand '{sub}' requires explicit approval.",
            True,
            False,
        )

    # 7. Structured ip inspection (allow read-only addr/link/route show).
    if exe == "ip":
        if any(tok in ("add", "del", "delete", "set", "flush", "replace", "change") for tok in args):
            return CommandRiskReport(
                CommandRisk.HIGH_RISK,
                argv,
                exe,
                "Mutating network command 'ip' requires explicit approval.",
                True,
                False,
            )
        return CommandRiskReport(CommandRisk.READ_ONLY, argv, exe, "Read-only network inspection.", False, False)

    # 8. find must not carry -exec/-delete/-fprint flags.
    if exe == "find":
        if any(a in _FIND_DANGEROUS_FLAGS for a in args):
            return CommandRiskReport(
                CommandRisk.HIGH_RISK,
                argv,
                exe,
                "'find' with mutating/exec flags requires explicit approval.",
                True,
                False,
            )
        return CommandRiskReport(CommandRisk.READ_ONLY, argv, exe, "Read-only file discovery.", False, False)

    # 9. Known mutating/script/shell binaries require approval.
    if exe in _MUTATING_BINS:
        return CommandRiskReport(
            CommandRisk.MUTATING,
            argv,
            exe,
            f"Mutating or script command '{exe}' requires explicit approval.",
            True,
            False,
        )

    # 10. Verified read-only inspection binaries without operators/sensitive paths.
    if exe in _READ_ONLY_BINS:
        return CommandRiskReport(CommandRisk.READ_ONLY, argv, exe, f"Read-only command '{exe}'.", False, False)

    # 11. Unknown commands are treated cautiously (never silently allowed!).
    return CommandRiskReport(
        CommandRisk.MUTATING,
        argv,
        exe,
        f"Unrecognized command '{exe}' requires explicit approval.",
        True,
        False,
    )
