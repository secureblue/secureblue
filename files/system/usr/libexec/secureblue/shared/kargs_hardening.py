# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Common data for kernel argument hardening."""

import dataclasses
import json
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Sequence

from .sandbox import SandboxedFunction
from .secure_boot import Bootloader
from .utils import BootcBackend

bootc_kargs_file = "/usr/lib/bootc/kargs.d/10-secureblue.toml"
with open(bootc_kargs_file, "rb") as f:
    DEFAULT_KARGS = tomllib.load(f)["kargs"]

if not isinstance(DEFAULT_KARGS, list) or not all(isinstance(karg, str) for karg in DEFAULT_KARGS):
    raise ValueError(f"Invalid kargs entry (not a list of strings) in {bootc_kargs_file}")

DEFAULT_KARGS = cast("list[str]", DEFAULT_KARGS)

try:
    with open("/usr/lib/bootc/kargs.d/20-nvidia.toml", "rb") as f:
        IMAGE_NVIDIA_KARGS = tomllib.load(f)["kargs"]
except FileNotFoundError:
    IMAGE_NVIDIA_KARGS = None

DISABLE_32_BIT = "ia32_emulation=0"

FORCE_NOSMT = "nosmt=force"

UNSTABLE_KARGS = [
    "amd_iommu=force_isolation",
    "bdev_allow_write_mounted=0",
    "debugfs=off",
    "efi=disable_early_pci_dma",
    "gather_data_sampling=force",
    "mem_encrypt=on",
    "oops=panic",
    "page_table_check=on",
]


@dataclass
class SetKargs:
    add: list[str]
    remove: list[str]


def serialize(request: SetKargs) -> str:
    """Serialises a data object to be passed to the inner function."""

    return json.dumps(dataclasses.asdict(request))


def deserialize(request: str) -> SetKargs:
    """Deserialises a data object passed to the inner function.

    Raises:
        TypeError: Unexpected fields for action.
    """

    data = json.loads(request)

    # TypeError if there are unexpected or missing fields.
    return SetKargs(**data)


def apply_kargs(*, add: Sequence[str], remove: Sequence[str]) -> None:
    """Add and remove kernel arguments. Ignores remove kargs if not set."""
    bootc_backend = BootcBackend.from_running()
    bootloader = Bootloader.from_running()

    if bootc_backend == BootcBackend.COMPOSEFS and bootloader == Bootloader.SYSTEMD_BOOT:
        worker = SandboxedFunction(
            "set_kargs_uki.py",
            read_write_paths=["/boot/loader/"],
        )

        request = SetKargs(list(add), list(remove))
        exit_code = worker.run(stdin=serialize(request))

        if exit_code:
            print(f"Worker failed (exit {exit_code})", file=sys.stderr)
            sys.exit(exit_code)

    elif bootc_backend == BootcBackend.OSTREE and bootloader == Bootloader.GRUB2:
        rpm_ostree_cmd = ["/usr/bin/rpm-ostree", "kargs"]
        for karg in add:
            rpm_ostree_cmd.append(f"--append-if-missing={karg}")
        for karg in remove:
            rpm_ostree_cmd.append(f"--delete-if-present={karg}")
        subprocess.run(rpm_ostree_cmd, check=True)

    else:
        print(f"Unexpected bootc backend and bootloader combination: {bootc_backend}, {bootloader}")
        sys.exit(1)
