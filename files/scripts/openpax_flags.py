#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""
Set OpenPaX flags to opt out a list of binaries from W^X protections.
"""

import os
import stat
from typing import Final

WX_EXCEPTIONS: Final[list[str]] = [
    "/usr/bin/cosmic-app-library",
    "/usr/bin/cosmic-comp",
    "/usr/bin/cosmic-edit",
    "/usr/bin/cosmic-files",
    "/usr/bin/cosmic-initial-setup",
    "/usr/bin/cosmic-launcher",
    "/usr/bin/cosmic-panel",
    "/usr/bin/cosmic-settings",
    "/usr/bin/cosmic-term",
    "/usr/bin/cosmic-workspaces",
    "/usr/bin/gjs-console",
    "/usr/bin/gnome-control-center",
    "/usr/bin/gnome-session",
    "/usr/bin/gnome-shell",
    "/usr/bin/kded6",
    "/usr/bin/ksecretd",
    "/usr/bin/kwin_wayland",
    "/usr/bin/nautilus",
    "/usr/bin/plasma-keyboard",
    "/usr/bin/plasma-login-wallpaper",
    "/usr/bin/plasmashell",
    "/usr/bin/ptyxis",
    "/usr/bin/sddm",
    "/usr/bin/sddm-greeter-qt6",
    "/usr/bin/startplasma-login-wayland",
    "/usr/bin/startplasma-wayland",
    "/usr/bin/systemsettings",
    "/usr/lib64/trivalent/trivalent",
    "/usr/libexec/gnome-session-init-worker",
    "/usr/libexec/kactivitymanagerd",
    "/usr/libexec/kf6/baloo_file",
    "/usr/libexec/kf6/kauth/backlighthelper",
    "/usr/libexec/kf6/kconf_update",
    "/usr/libexec/kf6/kioworker",
    "/usr/libexec/kf6/polkit-kde-authentication-agent-1",
    "/usr/libexec/kscreenlocker_greet",
    "/usr/libexec/plasma-fallback-session-restore",
    "/usr/libexec/plasma-login-greeter",
    "/usr/libexec/plasmalogin-helper",
    "/usr/libexec/sddm-helper",
    "/usr/libexec/sddm-helper-start-wayland",
    "/usr/libexec/xdg-desktop-portal-cosmic",
]

ELF_MAGIC_NUMBER: Final[bytes] = b"\x7fELF"
PAX_XATTR: Final[bytes] = b"user.pax.flags"
PAX_NO_MPROTECT: Final[bytes] = b"m"


def is_elf_binary(fd: int) -> bool:
    """Return whether the file descriptor is an executable ELF binary"""
    mode = os.fstat(fd).st_mode
    executable_bits = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    is_executable_file = stat.S_ISREG(mode) and bool(mode & executable_bits)
    return is_executable_file and os.read(fd, len(ELF_MAGIC_NUMBER)) == ELF_MAGIC_NUMBER


def label_wx_exception_if_exists(path: str) -> None:
    open_flags = os.O_CLOEXEC | os.O_NOFOLLOW | os.O_RDONLY
    try:
        fd = os.open(path, open_flags)
    except FileNotFoundError:
        return
    try:
        if not is_elf_binary(fd):
            raise RuntimeError(f"{path} is not an executable ELF binary")
        os.setxattr(fd, PAX_XATTR, PAX_NO_MPROTECT)
    finally:
        os.close(fd)


def main() -> None:
    for path in WX_EXCEPTIONS:
        label_wx_exception_if_exists(path)


if __name__ == "__main__":
    main()
