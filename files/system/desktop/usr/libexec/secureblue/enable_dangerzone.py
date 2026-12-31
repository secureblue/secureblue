#!/usr/bin/python3 -Es

# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""
Toggle settings needed for Dangerzone (sandboxed PDF sanitizer): https://dangerzone.rocks/
"""

import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from files.system.usr.libexec.secureblue.shared import ptrace, utils
else:
    from shared import ptrace, utils


def main() -> int:
    """Main script entrypoint."""

    try:
        subprocess.run(
            ["/usr/bin/rpm", "-q", "dangerzone"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
    except subprocess.CalledProcessError:
        print("Dangerzone is not installed on this system. Unable to enable Dangerzone.")
        return 1

    match ptrace.get_ptrace_status():
        case ptrace.PtraceStatus.CONTAINER_ONLY | ptrace.PtraceStatus.RESTRICTED:
            print("ptrace support is already enabled for Dangerzone.")
            return 0
        case ptrace.PtraceStatus.UNRESTRICTED:
            print("ptrace support is already enabled for Dangerzone.")
            print("WARNING: ptrace is enabled and *unrestricted*! (ptrace_scope = 0)")
            return 0
        case _:
            pass

    print("Dangerzone requires container-domain ptrace support.")
    if not utils.ask_yes_no("Continue to enable Dangerzone?"):
        print("Canceling.")
        return 0

    try:
        print("Ensuring ptrace is allowed in containers...")
        subprocess.run(["/usr/bin/ujust", "set-ptrace", "container"], check=True)
    except subprocess.CalledProcessError:
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
