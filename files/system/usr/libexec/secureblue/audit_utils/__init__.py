#!/usr/bin/python3 -Es

# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""
Utils for system auditing.
"""

import asyncio
import os
import re
import subprocess
import textwrap
from pathlib import Path
from typing import Final

from auditor import AuditError, Status, gettext_marker
from shared.anticheat import MMAP_RND_BITS_ANTICHEAT
from shared.utils import get_config_dir

from .containers import ContainersPolicyAudit

PASS: Final = Status.PASS
INFO: Final = Status.INFO
WARN: Final = Status.WARN
FAIL: Final = Status.FAIL
UNKNOWN: Final = Status.UNKNOWN


_: Final = gettext_marker()


def get_width() -> int:
    """Get the width in columns to be used for reports."""
    try:
        width = min(max(80, os.get_terminal_size().columns), 100)
    except OSError:
        width = 80
    return width


def _format_legend_entry(status: Status, description: str, width: int = 80) -> str:
    """Format legend entry"""
    key_str = f"[{status.to_str_in_color()}]: "
    key_str_width = len(status.name) + 4
    description = re.sub(r"\s+", " ", description.strip())
    lines = textwrap.wrap(description, width=width - key_str_width)
    if not lines:
        return f"{key_str}\n"
    entry = f"{key_str}{lines[0]}\n"
    for line in lines[1:]:
        entry += f"{' ' * key_str_width}{line}\n"
    return entry


def get_legend(width: int = 80) -> str:
    """Get legend to be printed with --help option."""
    legend = _("The following status indicators accompany checks run by the audit script:")
    legend += "\n\n"
    status_descriptions: dict[Status, str] = {
        FAIL: _("check failed - the configuration may be less secure."),
        WARN: _("partial failure, or less significant issue detected."),
        PASS: _("check passed - no problems detected."),
        UNKNOWN: _("unable to perform check (usually due to a file permission issue)."),
    }
    for status, desc in status_descriptions.items():
        legend += _format_legend_entry(status, desc, width)
    legend += "\n"
    legend += _("For flatpak checks, the status indicators have more specific meanings:")
    legend += "\n\n"
    flatpak_status_descriptions: dict[Status, str] = {
        FAIL: _("""app has permissions that can be used as sandbox escapes, allow it to modify
            its own permissions, or otherwise grant very broad access to the system (e.g. access
            to certain directories, direct D-Bus access, X11)."""),
        WARN: _("""app has permissions that have some sandbox escape potential or otherwise
            weaken security (e.g. PulseAudio, Bluetooth, not using hardened_malloc)."""),
        INFO: _("""no potential sandbox escapes detected but some permissions could increase
            attack surface or have privacy implications (e.g. network access)."""),
        PASS: _("no app permissions flagged (however, not all permissions are audited)."),
    }
    for status, desc in flatpak_status_descriptions.items():
        legend += _format_legend_entry(status, desc, width)
    legend += "\n" + textwrap.fill(
        textwrap.dedent(
            _("""\
            Note that some flatpak apps require broad permissions to function. Permissions being
            flagged by the audit script do not necessarily mean that action should be taken.
            """)
        ),
        width=width,
    )
    legend += "\n\n" + textwrap.fill(
        textwrap.dedent(
            _("""\
            A configuration file at `{0}` accepts two top-level keys: an array `{1}` of categories
            of checks to skip entirely, and a table `{2}` of checks whose output should be
            suppressed if their status matches the provided value. For example:
            """).format("$HOME/.config/secureblue/audit.toml", "skip", "expected")
        ),
        width=width,
    )
    legend += textwrap.dedent(
        """

        ```
        skip = ["flatpak"]

        [expected]
        "{0}" = "{fail}"
        "{1}" = "{info}"
        ```
        """.format(
            _("Ensuring no modprobe overrides"),
            _("Checking whether webcam module is disabled"),
            fail=_("FAIL").lower(),
            info=_("INFO").lower(),
        )
    )
    return legend


class AsyncProcessError(AuditError):
    """An asynchronous subprocess command returned a nonzero exit code."""


async def async_command_stdout(cmd: str, *args: str, check: bool = True) -> str:
    """Asynchronously run a command in the shell and return the contents of stdout."""
    # nosemgrep: dangerous-subprocess-use-audit, dangerous-asyncio-create-exec-audit
    sub = await asyncio.create_subprocess_exec(
        cmd, *args, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    (stdout, stderr) = await sub.communicate()
    # pylint: disable=use-implicit-booleaness-not-comparison-to-zero
    if check and sub.returncode != 0:
        msg = f"async command `{cmd} {' '.join(args)}` returned nonzero exit code {sub.returncode}"
        raise AsyncProcessError(msg, stderr)
    return stdout.decode("utf-8", errors="replace").strip()


async def get_flatpak_permissions(name: str, version: str) -> str:
    """Get permissions for an installed flatpak."""
    return await async_command_stdout("flatpak", "info", "--show-permissions", name, version)


def normalize_sysctl(sysctl: str) -> str:
    """Normalize a sysctl value."""
    result = re.sub(r"\s+", " ", sysctl.strip())
    replacements = {"disabled": "0", "enabled": "1"}
    return replacements.get(result, result)


def validate_sysctl(sysctl: str, actual: str, expected: str) -> Status:
    """Validate a sysctl value against an expected value."""
    match sysctl:
        case "kernel.sysrq":
            # Allow only keyboard control (SAK, unraw) for SysRq key
            # https://www.kernel.org/doc/html/latest/admin-guide/sysrq.html
            sysrq = int(actual)
            allowed_mask = 0x4 | int(expected)
            return PASS if sysrq & allowed_mask == sysrq else FAIL
        case "kernel.yama.ptrace_scope":
            # Higher values are more stringent.
            return PASS if int(actual) >= int(expected) else FAIL
        case "vm.mmap_rnd_bits":
            rnd_bits = int(actual)
            if rnd_bits >= int(expected):
                return PASS
            if rnd_bits >= MMAP_RND_BITS_ANTICHEAT:
                return WARN
            return FAIL
        case _:
            return PASS if actual == expected else FAIL


def analyze_active_container_policy() -> tuple[ContainersPolicyAudit, str]:
    """
    Analyze active containers policy. Returns the results of the analysis and
    the path of the policy file.
    """
    distro_policy_file = Path("/usr/share/containers/policy.json")
    system_policy_file = Path("/etc/containers/policy.json")
    user_policy_file = get_config_dir() / "containers/policy.json"

    if user_policy_file.exists():
        active_policy_file = user_policy_file
    elif system_policy_file.exists():
        active_policy_file = system_policy_file
    else:
        active_policy_file = distro_policy_file

    return ContainersPolicyAudit.from_file(active_policy_file), str(active_policy_file)
