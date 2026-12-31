# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""
Various utility functions used in secureblue scripts.
"""

import dataclasses
import enum
import json
import os
import platform
import re
import subprocess
import sys
import textwrap
import time
from functools import partialmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, assert_never

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


class ToggleMode(enum.StrEnum):
    """Valid mode for toggle script: 'on', 'off', 'status', or 'help'."""

    ON = "on"
    OFF = "off"
    STATUS = "status"
    HELP = "help"


class CommandUsageError(Exception):
    """Error in command-line arguments."""


def parse_basic_toggle_args(*, prompt: str | None = None) -> ToggleMode:
    """
    Parse command-line arguments into a ToggleMode. Raises CommandUsageError on invalid arguments.
    """
    argc_interactive = 1
    argc_on_off = 2

    if prompt is not None and len(sys.argv) == argc_interactive:
        # Ask interactively.
        return ToggleMode.ON if ask_yes_no(prompt) else ToggleMode.OFF

    if len(sys.argv) == argc_on_off:
        # Take mode from first argument, i.e. 'on' or 'off'.
        mode = sys.argv[1].casefold()
    else:
        raise CommandUsageError("Too many options specified")

    if mode in ("help", "-h", "--help"):
        return ToggleMode.HELP

    try:
        return ToggleMode(mode)
    except ValueError as e:
        raise CommandUsageError("Invalid option selected") from e


class BootcBackend(enum.Enum):
    """A bootc storage backend: either `OSTREE` (legacy) or `COMPOSEFS` (UKI)."""

    COMPOSEFS = enum.auto()
    OSTREE = enum.auto()

    @classmethod
    def from_running(cls) -> BootcBackend:
        """Gets the `BootcBackend` of the running system."""
        return cls.OSTREE if Path("/usr/bin/rpm-ostree").exists() else cls.COMPOSEFS


class Image(enum.Enum):
    """Fedora atomic base image"""

    SILVERBLUE = enum.auto()
    KINOITE = enum.auto()
    SERICEA = enum.auto()
    COSMIC = enum.auto()
    COREOS = enum.auto()
    IOT = enum.auto()

    @classmethod
    def from_running(cls) -> Image | None:
        """Gets the `Image` of the running system."""
        os_release = platform.freedesktop_os_release()
        image = os_release["IMAGE_ID"]  # e.g. silverblue-main-hardened
        image_prefix = image.split("-", maxsplit=1)[0]
        return cls.by_alias(image_prefix)

    @classmethod
    def by_alias(cls, alias: str) -> Image | None:
        """Look up Image enum instance by alias."""
        alias = alias.casefold()
        aliases: dict[Image, Sequence[str]] = {
            cls.SILVERBLUE: ("silverblue", "gnome"),
            cls.KINOITE: ("kinoite", "kde", "plasma"),
            cls.SERICEA: ("sericea", "sway"),
            cls.COSMIC: ("cosmic",),
            cls.COREOS: ("securecore", "coreos"),
            cls.IOT: ("iot",),
        }
        for image, image_aliases in aliases.items():
            if alias in image_aliases:
                return image
        return None

    def is_server(self) -> bool:
        """Is the image a server image?"""
        return self in (Image.COREOS, Image.IOT)

    def is_desktop(self) -> bool:
        """Is the image a desktop image?"""
        return not self.is_server()


@dataclasses.dataclass(frozen=True)
class BootcImageRef:
    """Bootc OCI image reference data"""

    uri: str
    tag: str | None
    digest: str | None
    signed: bool
    staged: bool

    def with_tag(self) -> str:
        if self.tag is None:
            raise ValueError("Image reference has no tag")
        return f"{self.uri}:{self.tag}"

    def with_digest(self) -> str:
        if self.digest is None:
            raise ValueError("Image reference has no digest")
        return f"{self.uri}@{self.digest}"

    def with_tag_and_digest(self) -> str:
        if self.tag is None:
            raise ValueError("Image reference has no tag")
        if self.digest is None:
            raise ValueError("Image reference has no digest")
        return f"{self.uri}:{self.tag}@{self.digest}"

    def replace(self, **kwargs: Any) -> Self:
        return dataclasses.replace(self, **kwargs)


def current_image_ref() -> BootcImageRef:
    """
    Get the image reference of the current latest deployment. This is the
    staged deployment if an update is staged, or the booted deployment
    otherwise.
    """
    match BootcBackend.from_running():
        case BootcBackend.COMPOSEFS:
            with open("/run/bootc/status.json", "rb") as f:
                bootc_status = json.load(f)
                try:
                    image_data = bootc_status["status"]["staged"]["image"]
                    is_staged = True
                except KeyError:
                    image_data = bootc_status["status"]["booted"]["image"]
                    is_staged = False
                image_ref = image_data["image"]["image"]
                if not isinstance(image_ref, str):
                    raise ValueError("Container image reference should be a JSON string")
                digest = image_data["imageDigest"]
                is_signed = image_data["image"].get("signature") == "containerPolicy"
        case BootcBackend.OSTREE:
            ostree_status = command_stdout("/usr/bin/rpm-ostree", "status", "--json")
            image_data = json.loads(ostree_status)["deployments"][0]
            image_ref = image_data["container-image-reference"]
            if not isinstance(image_ref, str):
                raise ValueError("Container image reference should be a JSON string")
            prefix, _, image_ref = image_ref.partition(":")
            is_signed = prefix == "ostree-image-signed"
            image_ref = image_ref.removeprefix("docker://")
            digest = image_data["container-image-reference-digest"]
            is_staged = image_data["staged"]
        case _ as unreachable:
            assert_never(unreachable)
    uri, _, tag = image_ref.rpartition(":")
    return BootcImageRef(
        uri=uri, tag=tag or None, digest=digest, signed=is_signed, staged=is_staged
    )


def print_wrapped(text: str, *, width: int = 70) -> None:
    """Print text to stdout, wrapped to the given width."""
    print(textwrap.fill(" ".join(text.split()), width=width))


def print_err(text: str) -> None:
    """Print text to stderr in bold and red."""
    print(f"\x1b[1m\x1b[31m{text}\x1b[0m", file=sys.stderr)


def command_stdout(*args: str | Path, check: bool = True) -> str:
    """Run a command in the shell and return the contents of stdout."""
    # We only call this with trusted inputs and do not set shell=True.
    # nosemgrep: dangerous-subprocess-use-audit
    return subprocess.run(args, capture_output=True, check=check, text=True).stdout.strip()


def command_succeeds(*args: str) -> bool:
    """Run a command in the shell and return whether it completes with return code 0."""
    # We only call this with trusted inputs and do not set shell=True.
    # nosemgrep: dangerous-subprocess-use-audit
    ret_code = subprocess.run(
        args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    ).returncode
    return ret_code == 0


def get_config_dir() -> Path:
    """Return the directory stored in XDG_CONFIG_HOME, or ~/.config if unset."""
    default = Path.home() / ".config"
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", default))
    # All paths set in these environment variables must be absolute.
    # If an implementation encounters a relative path in any of these variables,
    # it should consider the path invalid and ignore it.
    if not xdg_config or not xdg_config.is_absolute():
        xdg_config = default
    # If, when attempting to write a file, the destination directory is non-existent
    # an attempt should be made to create it with permission 0700.
    if not xdg_config.is_dir():
        os.mkdir(xdg_config, 0o700)
    return xdg_config


def parse_config(
    stream: Iterable[str], *, sep: str = "=", comment: str = "#", section_start: str = "["
) -> dict[str, str]:
    """
    Parse a text stream as a simple configuration file with keys and values separated
    by the given separator ("=" by default).
    """
    config = {}
    for raw_line in stream:
        line = raw_line.strip()
        if sep not in line or line.startswith((comment, section_start)):
            continue
        key, value = line.split(sep, maxsplit=1)
        config[key.strip()] = value.strip()
    return config


def parse_kernel_cmdline(cmdline: str) -> dict[str, str | None]:
    """
    Parse kernel cmdline into a key-value mapping. Later kernel arguments
    override earlier ones with the same key, so this represents the kargs that
    are actually applied. Parameter names are normalized by replacing hyphens
    with underscores. Double-quoted values are interpreted as documented here:
    https://www.kernel.org/doc/html/latest/admin-guide/kernel-parameters.html#special-handling
    """
    kargs_map = {}
    split_by_quotes = cmdline.split('"')
    if len(split_by_quotes) % 2 == 0:
        raise ValueError("Unmatched double-quote character in kernel command-line")
    segments = iter(split_by_quotes)
    first_segment = True
    non_whitespace_char = re.compile(r"\S")
    try:
        while True:
            unquoted_segment = next(segments)
            if not first_segment and re.match(non_whitespace_char, unquoted_segment):
                raise ValueError(
                    "Closing double-quote must be followed by whitespace in kernel command-line"
                )
            first_segment = False
            for karg in unquoted_segment.split():
                key, sep, value = karg.partition("=")
                key = key.replace("-", "_")
                value = value if sep else None
                kargs_map[key] = value
            quoted_segment = next(segments)
            if unquoted_segment.endswith("="):
                kargs_map[key] = quoted_segment
            else:
                raise ValueError("Opening double-quote must follow = in kernel command-line")
    except StopIteration:
        return kargs_map


def is_module_loaded(module_name: str) -> bool:
    """Check whether the passed module name is currently loaded"""

    try:
        with open("/proc/modules", encoding="utf8") as fd:
            return any(line.startswith(module_name + " ") for line in fd)
    except OSError:
        return False


def loaded_kernel_modules() -> frozenset[str]:
    """Get the set of currently loaded kernel modules."""
    with open("/proc/modules", encoding="utf8") as f:
        return frozenset(line.split(maxsplit=1)[0] for line in f)


def is_rpm_package_installed(name: str) -> bool:
    """Checks if the given RPM package is installed."""
    # slow to import and causes CI issues, so only import here
    import rpm  # noqa: PLC0415

    ts = rpm.TransactionSet()
    matches = ts.dbMatch("name", name)
    return len(matches) > 0


def logout(prompt: str | None = None) -> None:
    if prompt is not None and not ask_yes_no(prompt):
        return
    match Image.from_running():
        case Image.SERICEA:
            subprocess.run(["/usr/sbin/swaymsg", "exit"], check=True)
        case Image.KINOITE:
            subprocess.run(
                ["/usr/bin/qdbus-qt6", "org.kde.Shutdown", "/Shutdown", "logout"], check=True
            )
        case Image.SILVERBLUE:
            subprocess.run(["/usr/bin/gnome-session-quit", "--logout"], check=True)
        case _:
            user = command_stdout("/usr/bin/whoami")
            subprocess.run(["/usr/bin/loginctl", "terminate-user", user], check=True)


def is_using_vpn() -> bool:
    """Returns whether an OpenVPN or Wireguard VPN is currently in use."""

    # Check for Wireguard VPN use.
    wg_out = command_stdout("/usr/bin/ip", "link", "show", "type", "wireguard")
    if wg_out:
        return True

    # For OpenVPN, we need to figure out whether the default route is via a TUN/TAP interface.
    # Otherwise, we'd detect virtual networks, etc.
    has_openvpn = False
    route_out = command_stdout("/usr/bin/ip", "route", "show", "default")
    tuntap_out = command_stdout("/usr/bin/ip", "tuntap", "list")
    for tuntap in tuntap_out.splitlines():
        # `ip tuntap list` has each interface on its own line, as "dev0: info1 info2 ...".
        tuntap_interface = tuntap.split(":", maxsplit=1)[0]
        if f"dev {tuntap_interface}" in route_out:
            has_openvpn = True
            break

    return has_openvpn


def interruptible_ask(prompt: str) -> str:
    """Ask for a string input, strip whitespace, and exit gracefully if interrupted."""
    prompt = " ".join(prompt.split())
    prompt = textwrap.fill(prompt) + " "
    try:
        return input(prompt).strip()
    except KeyboardInterrupt, EOFError:
        print()
        sys.exit(130)


def ask_yes_no(prompt: str) -> bool:
    """Returns the user's preference between yes/y (True) and no/n (False)."""
    while True:
        match interruptible_ask(prompt + " [y/n] ").casefold():
            case "y" | "yes":
                return True
            case "n" | "no":
                return False
            case _:
                print("Please enter y (yes) or n (no).")


def ask_option(options_count: int) -> int:
    """Returns the user's chosen number between 1 and options_count."""

    while True:
        raw_option = interruptible_ask(f"Choose an option [1-{options_count}]: ")
        if raw_option.isdigit():
            option = int(raw_option)
            if 1 <= option <= options_count:
                print()
                return option
        print(f"Please enter a number between 1 and {options_count}.")


def get_selinux_booleans(*booleans: str) -> frozenset[str]:
    """Get list of SELinux booleans and return the set of all of them that are true/on."""
    output = command_stdout("/usr/bin/getsebool", *booleans)
    split_lines = (line.split(" --> ", maxsplit=1) for line in output.splitlines())
    return frozenset(key for key, value in split_lines if value == "on")


def set_selinux_booleans(sebools: dict[str, bool], *, permanent: bool = True) -> None:
    """Set SELinux booleans"""
    args = (
        ["/usr/bin/setsebool"]
        if os.getuid() == 0
        else ["/usr/bin/run0", "-i", "/usr/bin/setsebool"]
    )
    if permanent:
        args.append("-P")
    for key, value in sebools.items():
        args.append(f"{key}={'on' if value else 'off'}")
    subprocess.run(args, check=True)


@dataclasses.dataclass(frozen=True)
class SystemdService:
    """
    A systemd service.

    Attributes:
        name (str): The unit name, e.g. "dnsconfd.service".
    """

    name: str
    is_user: bool = False

    def _do_systemctl_action(self, *actions: str) -> None:
        """
        Perform an action on a systemd service. Retry and eventually log on failure.

        Args:
            action (str): systemctl action (e.g. "start")
        """

        if self.is_user:
            actions = ("--user", *actions)

        systemctl = subprocess.run(  # nosec
            ["/usr/bin/systemctl", *actions, self.name], check=False, capture_output=True
        )

        if not systemctl.returncode:
            # All good.
            return

        # Error, so wait a few seconds and try again.
        time.sleep(3)
        # nosemgrep: dangerous-subprocess-use-audit
        systemctl = subprocess.run(  # nosec
            ["/usr/bin/systemctl", *actions, self.name], check=False, stdout=subprocess.PIPE
        )

        if systemctl.returncode:
            print(f"Failed to {' '.join(actions)} {self.name}.", file=sys.stderr)
            sys.exit(systemctl.returncode)

    disable = partialmethod(_do_systemctl_action, "disable")
    disable_now = partialmethod(_do_systemctl_action, "disable", "--now")
    enable = partialmethod(_do_systemctl_action, "enable")
    enable_now = partialmethod(_do_systemctl_action, "enable", "--now")
    stop = partialmethod(_do_systemctl_action, "stop")
    start = partialmethod(_do_systemctl_action, "start")
    mask = partialmethod(_do_systemctl_action, "mask")
    unmask = partialmethod(_do_systemctl_action, "unmask")

    def _is(self, state: str) -> bool:
        # nosemgrep: dangerous-subprocess-use-audit
        systemctl = subprocess.run(  # nosec
            ["/usr/bin/systemctl", f"is-{state}", "--quiet", self.name],
            check=False,
            capture_output=True,
        )
        return not systemctl.returncode

    def is_enabled(self) -> bool:
        """Returns whether the systemd service is enabled."""
        return self._is("enabled")

    def is_active(self) -> bool:
        """Returns whether the systemd service is active."""
        return self._is("active")
