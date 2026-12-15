#!/usr/bin/python3 -Es

# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Toggle anticheat support"""

import sys
from typing import Final, assert_never

from set_ptrace import check_ptrace_scope
from shared.anticheat import (
    MMAP_RND_BITS_ANTICHEAT,
    MMAP_RND_BITS_DEFAULT,
    SYSCTL_CONF_PATH,
    SYSCTL_PROC_PATH,
)
from shared.ptrace import PtraceStatus, get_ptrace_status
from shared.sandbox import SandboxedFunction
from shared.utils import CommandUsageError, ToggleMode, parse_basic_toggle_args

HELP_MESSAGE: Final[str] = """\
Enable or disable anticheat support.

Usage:
ujust set-anticheat-support
    Enables or disables interactively based on the user's preference.

ujust set-anticheat-support on
    Enables anticheat support; does nothing if already on.

ujust set-anticheat-support off
    Disables anticheat support; does nothing if already off.

ujust set-anticheat-support status
    Reports if anticheat support is enabled or disabled.

ujust set-anticheat-support --help
    Prints this message.
"""

ANTICHEAT_FUNCTION: Final[SandboxedFunction] = SandboxedFunction(
    "anticheat.py",
    read_write_paths=["/etc"],
    remove_sandbox_arguments=["--property=ProcSubset=pid", "--property=ProtectKernelTunables=yes"],
)


def mmap_rnd_bits() -> int:
    """Get value of sysctl vm.mmap_rnd_bits."""
    with open(SYSCTL_PROC_PATH, "rb") as f:
        return int(f.read())


def get_anticheat_status() -> tuple[bool, PtraceStatus, int]:
    """Get current anticheat support status."""
    ptrace_status = get_ptrace_status()
    rnd_bits = mmap_rnd_bits()
    anticheat = (
        ptrace_status in (PtraceStatus.RESTRICTED, PtraceStatus.UNRESTRICTED)
    ) and rnd_bits <= MMAP_RND_BITS_ANTICHEAT
    return anticheat, ptrace_status, rnd_bits


def print_anticheat_status() -> None:
    """Print current anticheat support status."""
    anticheat, ptrace_status, rnd_bits = get_anticheat_status()

    print(f"Anticheat support: {'enabled' if anticheat else 'disabled'}")

    match ptrace_status:
        case PtraceStatus.DISABLED:
            print("ptrace: disabled")
        case PtraceStatus.ADMIN_ONLY:
            print("ptrace: available only to administrative users")
        case PtraceStatus.CONTAINER_ONLY:
            print("ptrace: container-only, restricted")
        case PtraceStatus.RESTRICTED:
            print("ptrace: enabled, restricted")
        case PtraceStatus.UNRESTRICTED:
            print("ptrace: WARNING: Unrestricted ptrace is enabled!")
        case _ as unreachable:
            assert_never(unreachable)

    print(f"ASLR bits: {rnd_bits}")


def enable_anticheat() -> int:
    """Enable anticheat support."""
    check_ptrace_scope()
    anticheat, _, _ = get_anticheat_status()
    if anticheat and SYSCTL_CONF_PATH.exists():
        print("Anticheat support is already enabled.")
        return 0

    return ANTICHEAT_FUNCTION.run("on")


def disable_anticheat() -> int:
    """Disable anticheat support."""
    check_ptrace_scope()
    ptrace_status = get_ptrace_status()
    rnd_bits = mmap_rnd_bits()
    if (
        ptrace_status == PtraceStatus.DISABLED
        and rnd_bits >= MMAP_RND_BITS_DEFAULT
        and not SYSCTL_CONF_PATH.exists()
    ):
        print("Anticheat support is already disabled.")
        return 0

    return ANTICHEAT_FUNCTION.run("off")


def main() -> int:
    """Handle the arguments and run the script."""
    try:
        mode = parse_basic_toggle_args(prompt="Would you like anticheat support to be enabled?")
    except CommandUsageError as e:
        print(f"Usage error: {e}. See usage with --help.")
        return 2

    match mode:
        case ToggleMode.ON:
            return enable_anticheat()
        case ToggleMode.OFF:
            return disable_anticheat()
        case ToggleMode.STATUS:
            print_anticheat_status()
        case ToggleMode.HELP:
            print(HELP_MESSAGE)
        case _ as unreachable:
            assert_never(unreachable)
    return 0


if __name__ == "__main__":
    sys.exit(main())
