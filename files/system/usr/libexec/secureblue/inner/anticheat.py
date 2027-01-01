#!/usr/bin/python3 -Es

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

import contextlib
import os
import subprocess
import sys
from typing import Final

from shared.anticheat import (
    MMAP_RND_BITS_ANTICHEAT,
    MMAP_RND_BITS_DEFAULT,
    SYSCTL_CONF_PATH,
    SYSCTL_PROC_PATH,
)
from shared.ptrace import SEBOOL_CONTAINER_ALLOW_PTRACE, SEBOOL_DENY_PTRACE
from shared.utils import set_selinux_booleans

SYSCTL_CONF_TEXT: Final[str] = f"""\
# Reduce ASLR randomness bits to avoid breaking anticheat software
vm.mmap_rnd_bits = {MMAP_RND_BITS_ANTICHEAT}
"""


def enable_anticheat() -> None:
    """Enable (restricted) ptrace and reduce ASLR randomness bits to support anticheat."""
    set_selinux_booleans({SEBOOL_DENY_PTRACE: False})

    SYSCTL_CONF_PATH.write_text(SYSCTL_CONF_TEXT)
    os.chmod(SYSCTL_CONF_PATH, 0o0644)
    SYSCTL_PROC_PATH.write_text(str(MMAP_RND_BITS_ANTICHEAT))


def disable_anticheat() -> None:
    """Disable ptrace and restore ASLR randomness bits to the higher default."""
    set_selinux_booleans({SEBOOL_DENY_PTRACE: True, SEBOOL_CONTAINER_ALLOW_PTRACE: False})

    with contextlib.suppress(FileNotFoundError):
        os.remove(SYSCTL_CONF_PATH)
    SYSCTL_PROC_PATH.write_text(str(MMAP_RND_BITS_DEFAULT))


def main() -> int:
    required_args_count = 2
    if len(sys.argv) != required_args_count:
        return 1

    mode = sys.argv[1].casefold()
    try:
        match mode:
            case "on":
                enable_anticheat()
                print("Anticheat support enabled.")
                return 0
            case "off":
                disable_anticheat()
                print("Anticheat support disabled.")
                return 0
            case _:
                print("Please provide a valid argument (on/off).")
                return 1
    except subprocess.CalledProcessError:
        print("An unexpected error occurred.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
