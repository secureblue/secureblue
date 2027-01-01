# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""
Constants related to anticheat support
"""

from pathlib import Path
from typing import Final

MMAP_RND_BITS_ANTICHEAT: Final[int] = 30
MMAP_RND_BITS_DEFAULT: Final[int] = 32
SYSCTL_CONF_PATH: Final[Path] = Path("/etc/sysctl.d/80-anticheat-support.conf")
SYSCTL_PROC_PATH: Final[Path] = Path("/proc/sys/vm/mmap_rnd_bits")
