#!/usr/bin/python3 -Es

# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""
Auditing script for secureblue. See https://secureblue.dev/ for more info.
"""

import argparse
import asyncio
import configparser
import filecmp
import getpass
import glob
import os
import platform
import signal
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Final, assert_never

import yaml
from audit_flatpak import check_flatpak_permissions, parse_flatpak_permissions
from audit_utils import (
    analyze_active_container_policy,
    get_flatpak_permissions,
    get_legend,
    get_width,
    normalize_sysctl,
    validate_sysctl,
)
from auditor import (
    Audit,
    Note,
    Report,
    Status,
    audit,
    bold,
    categorize,
    depends_on,
    gettext_marker,
    global_audit,
)
from shared import anticheat, kargs_hardening
from shared.bluetooth import BLUE_MOD_FILE, BLUE_MOD_TEXT
from shared.ptrace import YAMA_DOC_URL, PtraceStatus, get_ptrace_status
from shared.utils import (
    BootcBackend,
    Image,
    SystemdService,
    command_stdout,
    command_succeeds,
    get_config_dir,
    get_selinux_booleans,
    is_module_loaded,
    is_using_vpn,
    loaded_kernel_modules,
    ostree_booted_image_ref,
    parse_config,
    parse_kernel_cmdline,
    print_err,
)

_: Final = gettext_marker()

PASS: Final = Status.PASS
INFO: Final = Status.INFO
WARN: Final = Status.WARN
FAIL: Final = Status.FAIL
UNKNOWN: Final = Status.UNKNOWN

CONFIG_FILE: Final[Path] = get_config_dir() / "secureblue/audit.toml"

SKIP_IF_ROOT: Final[str] = "skip-if-root"
SEBOOL_TRIVALENT_EXEC_FLATPAKS: Final[str] = "trivalent_exec_flatpaks"
SEBOOL_TRIVALENT_DRM: Final[str] = "trivalent_drm"
BAZAAR_APPID: Final[str] = "io.github.kolunmi.Bazaar"


@audit
def audit_kargs():
    """Check for hardened kernel arguments."""
    status = PASS
    notes = []
    rec = None

    cmdline = Path("/proc/cmdline").read_text(encoding="utf-8").rstrip()
    kargs_active = parse_kernel_cmdline(cmdline)

    kargs_expected: dict[str, tuple[Status, str | None]] = dict.fromkeys(
        kargs_hardening.DEFAULT_KARGS, (FAIL, None)
    )
    if platform.machine() == "x86_64":
        kargs_expected[kargs_hardening.DISABLE_32_BIT] = (WARN, _("32-bit support"))
    kargs_expected[kargs_hardening.FORCE_NOSMT] = (WARN, _("force-disable SMT"))
    kargs_expected.update(dict.fromkeys(kargs_hardening.UNSTABLE_KARGS, (WARN, _("unstable"))))

    for karg, (severity, comment) in kargs_expected.items():
        key, sep, value = karg.partition("=")
        key = key.replace("-", "_")
        value = value if sep else None
        if key not in kargs_active or kargs_active[key] != value:
            status = status.downgrade_to(severity)
            if comment is None:
                note_text = _("Missing kernel argument: {0}").format(karg)
            else:
                note_text = _("Missing kernel argument ({0}): {1}").format(comment, karg)
            notes.append(Note(note_text, severity))

    if status != PASS:
        rec = _("To set hardened kernel arguments, run:") + "\n$ ujust set-kargs-hardening"

    yield Report(_("Checking for hardened kernel arguments"), status, notes=notes, recs=rec)


@audit
def audit_sysctl():  # noqa: C901
    """Check for sysctl overrides."""
    sysctl_file = "/usr/lib/sysctl.d/55-hardening.conf"
    with open(sysctl_file, encoding="utf-8") as f:
        conf = f.readlines()
    sysctl_expected = parse_config(conf)
    status = PASS
    notes = []
    permission_error = False
    for sysctl, expected in sysctl_expected.items():
        sysctl_path = f"/proc/sys/{sysctl.replace('.', '/')}"
        for path in glob.iglob(sysctl_path):
            try:
                with open(path, encoding="utf-8") as f:
                    actual = normalize_sysctl(f.read())
            except PermissionError:
                status = status.downgrade_to(INFO)
                permission_error = True
                continue
            exception = False
            exceptions: list[tuple[bool, list[str]]] = [
                (
                    (sysctl == "kernel.printk" and actual == "15 3 3 3"),
                    [
                        _("{0} should be {1}, but is actually {2}.").format(
                            sysctl, expected, actual
                        ),
                        _("This is likely due to a kernel fault, as documented in `{0}`.").format(
                            "man 2 syslog"
                        ),
                    ],
                ),
                (
                    (
                        sysctl == "crypto.af_alg_restrict"
                        and actual == "1"
                        and SystemdService("bluetooth.service").is_active()
                    ),
                    [
                        _("{0} should be {1}, but is actually {2}.").format(
                            sysctl, expected, actual
                        ),
                        _("This is to support Bluetooth functionality."),
                    ],
                ),
            ]
            for condition, note_lines in exceptions:
                if condition:
                    exception = True
                    status = status.downgrade_to(WARN)
                    notes.append(Note("\n".join(note_lines), WARN))
                    break
            if exception:
                break
            sysctl_status = validate_sysctl(sysctl, actual, expected)
            if sysctl_status != PASS:
                status = status.downgrade_to(sysctl_status)
                notes.append(
                    Note(
                        _("{0} should be {1}, but is actually {2}.").format(
                            sysctl, expected, actual
                        ),
                        sysctl_status,
                    )
                )
                break
    if permission_error:
        notes.append(
            Note(_("Unable to read some sysctl settings. Run as root for full info."), INFO)
        )
    yield Report(_("Ensuring no sysctl overrides"), status, notes=notes)


@audit
def audit_signed_image(state):
    """Check that the secureblue image is signed."""

    state["image"] = Image.from_running()
    if BootcBackend.from_running() == BootcBackend.COMPOSEFS:
        # bootc doesn't give specific info on this; it's best handled as part of
        # audit_container_policy() which is also used by bootc.
        return

    image_ref = ostree_booted_image_ref()
    if image_ref.startswith("ostree-image-signed:"):
        status = PASS
        rec = None
    else:
        status = FAIL
        image_ref_no_prefix = image_ref.removeprefix("ostree-unverified-registry:")
        image_ref_no_prefix = image_ref_no_prefix.removeprefix("docker://")
        signed_image_ref = f"ostree-image-signed:docker://{image_ref_no_prefix}"
        rec = "\n".join(
            [
                _("The current image is not signed."),
                _("To rebase to a signed image, run the following command:"),
                f"$ rpm-ostree rebase {signed_image_ref}",
            ]
        )
    yield Report(_("Ensuring a signed image is in use"), status, recs=rec)


@audit
def audit_modprobe(state):  # noqa: C901
    """Check for modprobe overrides."""
    modprobe_dir = "/usr/lib/modprobe.d"
    modprobe_files = ("secureblue.conf", "secureblue-framebuffer.conf")
    blocked_modules = []
    for file in modprobe_files:
        with open(f"{modprobe_dir}/{file}", encoding="utf-8") as f:
            conf = f.readlines()
        for line in conf:
            words = line.strip().split(maxsplit=2)
            if words and words[0] in ("blacklist", "install"):
                # /proc/modules uses underscores in place of hyphens
                blocked_modules.append(words[1].replace("-", "_"))
    loaded_modules = loaded_kernel_modules()
    unwanted_modules = [mod for mod in blocked_modules if mod in loaded_modules]
    unwanted_modules.sort()
    status = PASS
    notes = []
    recs = []
    bluetooth_enabled: bool | None = None
    permission_error = False
    for mod in unwanted_modules:
        if mod in ("bluetooth", "btusb"):
            if bluetooth_enabled is None:
                try:
                    with open(BLUE_MOD_FILE) as f:
                        content = f.read()
                    bluetooth_enabled = content == BLUE_MOD_TEXT
                except FileNotFoundError:
                    bluetooth_enabled = False
                except PermissionError:
                    permission_error = True
                    bluetooth_enabled = False
            if bluetooth_enabled:
                status = status.downgrade_to(WARN)
                notes.append(
                    Note(
                        _(
                            "The module {0} is blocked in {1}, "
                            "but has been loaded due to Bluetooth support being enabled."
                        ).format(mod, modprobe_dir),
                        WARN,
                    )
                )
                continue
        status = FAIL
        notes.append(
            Note(
                _("The module {0} is blocked in {1}, but has been loaded anyway.").format(
                    mod, modprobe_dir
                ),
                FAIL,
            )
        )
    if bluetooth_enabled:
        rec_lines = [
            _("To disable Bluetooth support, run:"),
            "$ ujust set-bluetooth-modules off",
        ]
        recs.append("\n".join(rec_lines))
    if permission_error:
        notes.append(
            Note(_("Unable to read Bluetooth override file at {0}.").format(BLUE_MOD_FILE), WARN)
        )
    state["bluetooth_loaded"] = "bluetooth" in unwanted_modules
    yield Report(_("Ensuring no modprobe overrides"), status, notes=notes, recs=recs)


@audit
def audit_container_policy():
    """Check for modifications to container policy."""
    status = PASS
    notes = []
    rec = None
    policy_audit, policy_path = analyze_active_container_policy()

    if policy_path == "/usr/share/containers/policy.json":
        pass
    elif policy_path == "/etc/containers/policy.json":
        status = status.downgrade_to(INFO)
        message = _("Container policy has a system-wide override at {0}.").format(policy_path)
        notes.append(Note(message, INFO))
        rec = "\n".join(
            [
                message,
                _("To restore the default container policy, run:"),
                "$ run0 -i rm /etc/containers/policy.json",
            ]
        )
    else:
        status = status.downgrade_to(INFO)
        message = _("Container policy has a local override at {0}.").format(policy_path)
        notes.append(Note(message, INFO))
        rec = "\n".join(
            [
                message,
                _("To restore the default container policy, run:"),
                f"$ rm '{policy_path}'",
            ]
        )

    if not policy_audit.default_secure:
        status = status.downgrade_to(FAIL)
        notes.append(Note(_("The default container policy is insecure."), FAIL))

    insecure_scopes = []

    for transport_name, transport_policy in policy_audit.transports.items():
        if not transport_policy.default_secure:
            status = status.downgrade_to(FAIL)
            notes.append(
                Note(
                    _("The default container policy for transport '{0}' is insecure.").format(
                        transport_name
                    ),
                    FAIL,
                )
            )

        insecure_scopes += [
            f"{transport_name}:{scope}" for scope in transport_policy.insecure_scopes
        ]

    if insecure_scopes:
        status = status.downgrade_to(WARN)
        notes.append(
            Note(
                _(
                    "Signature validation is disabled for containers at the following scopes:\n{0}"
                ).format("\n".join(insecure_scopes)),
                WARN,
            )
        )

    yield Report(_("Analyzing container policy"), status, notes=notes, recs=rec)


@audit
def audit_unconfined_userns():
    """Ensure unconfined-domain processes cannot create user namespaces."""
    if command_stdout("ujust", "set-unconfined-userns", "status") == "disabled":
        status = PASS
        recs = None
    else:
        status = FAIL
        rec_lines = [
            _("Unconfined domain user namespace creation is permitted."),
            _("To disallow it, run:"),
            "$ ujust set-unconfined-userns off",
        ]
        recs = "\n".join(rec_lines)
    yield Report(_("Ensuring unconfined user namespace creation disallowed"), status, recs=recs)


@audit
def audit_container_userns(state):
    """Ensure container-domain processes cannot create user namespaces."""
    status = PASS
    recs = None
    container_userns = command_stdout("ujust", "set-container-userns", "status") != "disabled"
    state["container_userns_enabled"] = container_userns
    if container_userns:
        status = WARN
        rec_lines = [
            _("Container domain user namespace creation is permitted."),
            _("To disallow it, run:"),
            "$ ujust set-container-userns off",
        ]
        recs = "\n".join(rec_lines)
    yield Report(_("Ensuring container user namespace creation disallowed"), status, recs=recs)


@audit
def audit_trivalent_flatpak_exec(state):
    """Ensure Trivalent cannot execute flatpaks (a confinement escape vector)."""
    if not state["image"].is_desktop():
        return

    status = PASS
    recs = None

    trivalent_exec_flatpaks = SEBOOL_TRIVALENT_EXEC_FLATPAKS in get_selinux_booleans(
        SEBOOL_TRIVALENT_EXEC_FLATPAKS
    )

    if trivalent_exec_flatpaks:
        status = FAIL
        rec_lines = [
            _("Trivalent is permitted to execute flatpaks (a confinement escape vector)."),
            _("To disallow it (which breaks flatpak exec and integration), run:"),
            "$ run0 -i setsebool -P trivalent_exec_flatpaks off",
        ]
        recs = "\n".join(rec_lines)
    yield Report(_("Ensuring Trivalent cannot execute flatpaks"), status, recs=recs)


@audit
def audit_trivalent_drm(state):
    """Ensure Trivalent cannot execute the writable Widevine library."""
    if not state["image"].is_desktop():
        return

    status = PASS
    recs = None

    trivalent_drm = SEBOOL_TRIVALENT_DRM in get_selinux_booleans(SEBOOL_TRIVALENT_DRM)

    if trivalent_drm:
        status = FAIL
        rec_lines = [
            _("Trivalent is permitted to execute the writable Widevine library."),
            _("To disallow it (which breaks Protected Content playback), run:"),
            "$ run0 -i setsebool -P trivalent_drm off",
        ]
        recs = "\n".join(rec_lines)
    yield Report(
        _("Ensuring Trivalent cannot execute the writable Widevine library"), status, recs=recs
    )


@audit
def audit_anticheat(state):
    """Check for security reductions to support anticheat"""
    anticheat_conf_set = anticheat.SYSCTL_CONF_PATH.exists()
    state["anticheat_conf_set"] = anticheat_conf_set
    status = PASS
    note = None
    rec = None
    if anticheat_conf_set:
        status = WARN
        note = Note(
            _("The kernel tunable {0} has been reduced to support anticheat.").format(
                "vm.mmap_rnd_bits"
            ),
            status,
        )
        rec_lines = [
            note.text,
            _("To disable anticheat support, run:"),
            "$ ujust set-anticheat-support off",
        ]
        rec = "\n".join(rec_lines)
    yield Report(
        _("Checking for anticheat-related security degradations"), status, notes=note, recs=rec
    )


@audit
@depends_on("audit_container_userns", "audit_anticheat")
def audit_ptrace(state):
    """Ensure ptrace is forbidden."""
    ptrace_status = get_ptrace_status()
    state["ptrace_allowed"] = ptrace_status != PtraceStatus.DISABLED
    if state["anticheat_conf_set"]:
        command_rec = (
            _("To disable anticheat support and forbid ptrace, run:"),
            "$ ujust set-anticheat-support off",
        )
    else:
        command_rec = (_("To forbid ptrace, run:"), "$ ujust set-ptrace off")
    match ptrace_status:
        case PtraceStatus.DISABLED:
            status = PASS
            note = None
            rec = None
        case PtraceStatus.UNRESTRICTED:
            status = FAIL
            note_text = _("ptrace is allowed and **unrestricted** ({0})!").format(
                "ptrace_scope = 0"
            )
            note = Note(note_text, FAIL)
            rec_lines = [
                note_text,
                _("For more info on what this means, see:"),
                YAMA_DOC_URL,
                _("Check the configuration in /etc/sysctl.d to fix this."),
            ]
            rec = "\n".join(rec_lines)
        case PtraceStatus.RESTRICTED:
            status = WARN
            note_text = _("ptrace is allowed, but restricted to child processes ({0}).").format(
                "ptrace_scope = 1"
            )
            note = Note(note_text, WARN)
            rec_lines = [
                note_text,
                _("For more info on what this means, see:"),
                YAMA_DOC_URL,
                *command_rec,
            ]
            rec = "\n".join(rec_lines)
        case PtraceStatus.ADMIN_ONLY:
            status = INFO
            note_text = _("ptrace access is restricted to administrative users ({0}).").format(
                "ptrace_scope = 2"
            )
            note = Note(note_text, INFO)
            rec_lines = [
                note_text,
                _("For more info on what this means, see:"),
                YAMA_DOC_URL,
                *command_rec,
            ]
            rec = "\n".join(rec_lines)
        case PtraceStatus.CONTAINER_ONLY:
            status = WARN if state["container_userns_enabled"] else INFO
            note_text = _("ptrace on child processes ({0}) is allowed inside containers.").format(
                "ptrace_scope = 1"
            )
            note = Note(note_text, status)
            rec_lines = [note_text, *command_rec]
            rec = "\n".join(rec_lines)
        case unreachable:
            assert_never(unreachable)
    yield Report(_("Ensuring ptrace is forbidden"), status, notes=note, recs=rec)


@audit
def audit_usbguard():
    """Ensure usbguard is active."""
    if command_succeeds("systemctl", "is-enabled", "--quiet", "usbguard"):
        status = PASS
        note = None
        rec = None
        if command_succeeds("systemctl", "is-failed", "--quiet", "usbguard"):
            status = status.downgrade_to(WARN)
            note = Note(_("USBGuard is enabled but has failed to run."), WARN)
    else:
        status = FAIL
        note = Note(_("USBGuard is not enabled."), FAIL)
        rec_lines = [
            note.text,
            _("To set up USBGuard, run:"),
            "$ ujust setup-usbguard",
            _(
                "Caution: if you have already set up USBGuard, this will overwrite the existing policy."
            ),
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring USBGuard is active"), status, notes=note, recs=rec)


@audit
def audit_chronyd():
    """Ensure chronyd is active."""
    chronyd_service = "chronyd.service"
    if SystemdService(chronyd_service).is_enabled():
        status = PASS
        note = None
        rec = None
        if not SystemdService(chronyd_service).is_active():
            status = status.downgrade_to(WARN)
            note = Note(
                _("{0} is enabled but is inactive or has failed to run.").format(chronyd_service),
                WARN,
            )
    else:
        status = FAIL
        note = Note(_("{0} is not enabled.").format(chronyd_service), FAIL)
        rec_lines = [
            note.text,
            _("To start and enable it, run:"),
            f"$ systemctl enable --now {chronyd_service}",
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring chronyd is active"), status, notes=note, recs=rec)


@audit
@depends_on("audit_signed_image")
def audit_dns(state):
    """Ensure system DNS resolution is active and secure."""

    # Parse `ujust dns-selector status` output.
    status_out = command_stdout(
        "/usr/bin/python3", "-Es", "/usr/libexec/secureblue/dns_selector.py", "status"
    )
    flags = {}
    for line in status_out.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        flags[key.strip()] = value.strip()

    global_dns = flags.get("Global DNS") == "enabled"
    dnssec = flags.get("DNSSEC") == "enabled"
    trivalent_doh = flags.get("Trivalent DoH") == "enabled"
    unbound = flags.get("DNS Resolver") == "Unbound"

    recs = []
    notes = []
    status = PASS

    # INFO
    if not trivalent_doh and state["image"].is_desktop():
        status = INFO
        notes.append(Note(_("DNS over HTTPS in Trivalent is disabled."), INFO))
        recs.append(
            "\n".join(
                [
                    _("Consider using DNS over HTTPS in Trivalent to hide queries."),
                    _("However, if you use a VPN, this may cause DNS leaks."),
                    _("To enable it, run:"),
                    "$ ujust dns-selector",
                ]
            )
        )

    # WARN
    if unbound and not global_dns:
        status = WARN
        notes.append(Note(_("Secure global DNS is not configured."), WARN))
        recs.append(
            "\n".join(
                [
                    _("Consider using secure global DNS."),
                    _("However, if you use a VPN, this may cause DNS leaks."),
                    _("To enable it, run:"),
                    "$ ujust dns-selector",
                ]
            )
        )
    if not unbound:
        status = WARN
        notes.append(Note(_("The secure DNS resolver is not in use, possibly for a VPN."), WARN))
        recs.append(
            "\n".join(
                [
                    _("To view or reset your current DNS configuration, run:"),
                    "$ ujust dns-selector",
                ]
            )
        )

    # FAIL
    if unbound and not dnssec:
        status = FAIL
        notes.append(Note(_("Local DNSSEC validation is disabled."), FAIL))
        recs.append(
            "\n".join(
                [
                    _("You should enable local DNSSEC validation to prevent DNS hijacking."),
                    _("To enable it, run:"),
                    "$ ujust dns-selector dnssec on",
                ]
            )
        )
    if unbound and not global_dns and is_using_vpn():
        status = FAIL
        notes.append(
            Note(_("Using a VPN alongside Unbound without Global DNS may cause DNS leaks."), FAIL)
        )
        recs.append(
            "\n".join(
                [
                    _("If you use a VPN, switch your DNS resolver to systemd-resolved:"),
                    "$ ujust dns-selector resolver resolved",
                ]
            )
        )

    # Since we evaluate INFO -> WARN -> FAIL, put the most important ones first.
    notes.reverse()
    recs.reverse()

    yield Report(_("Ensuring system DNS resolution is secure"), status, notes=notes, recs=recs)


@audit
def audit_mac_randomization():
    """Ensure MAC randomization is enabled."""
    status = FAIL
    note = None
    conf_path = "/etc/NetworkManager/conf.d/rand_mac.conf"
    try:
        with open(conf_path, encoding="utf-8") as f:
            config = parse_config(f)
    except FileNotFoundError:
        pass
    except PermissionError:
        status = UNKNOWN
        note = Note(_("Unable to read file {0}.").format(conf_path), UNKNOWN)
    else:
        ethernet = config.get("ethernet.cloned-mac-address") in ("random", "stable")
        wifi = config.get("wifi.cloned-mac-address") in ("random", "stable")
        if ethernet and wifi:
            status = PASS
    if status == FAIL:
        rec_lines = [
            _("MAC randomization is not enabled."),
            _("To enable it, run:"),
            "$ ujust toggle-mac-randomization",
        ]
        rec = "\n".join(rec_lines)
    else:
        rec = None
    yield Report(_("Ensuring MAC randomization is enabled"), status, notes=note, recs=rec)


@audit
def audit_update_timer():
    """Ensure automatic updates are enabled."""
    status = PASS
    notes = []
    recs = []

    is_ostree = BootcBackend.from_running() == BootcBackend.OSTREE
    timer_unit = "rpm-ostreed-automatic.timer" if is_ostree else "bootc-upgrade.timer"
    service_unit = "rpm-ostreed-automatic.service" if is_ostree else "bootc-upgrade.service"

    # Check for upgrade timer or service failures.
    if not command_succeeds("systemctl", "is-enabled", "--quiet", timer_unit):
        status = FAIL
        note_text = _("{0} is disabled.").format(timer_unit)
        notes.append(Note(note_text, FAIL))
        rec_lines = [
            note_text,
            _("To enable it, run:"),
            f"$ systemctl enable --now {timer_unit}",
        ]
        recs.append("\n".join(rec_lines))
    elif command_succeeds("systemctl", "is-failed", "--quiet", service_unit):
        status = status.downgrade_to(WARN)
        notes.append(Note(_("{0} has failed to run.").format(service_unit), WARN))

    # For bootc/composefs systems, this is enough.
    if not is_ostree:
        yield Report(
            _("Ensuring automatic system updates are enabled"), status, notes=notes, recs=recs
        )
        return

    # On OSTree systems, also check the rpm-ostree config to see if updates are disabled.
    bad_rpm_ostreed_conf = False
    try:
        config = configparser.ConfigParser(delimiters=("=",))
        config.read("/etc/rpm-ostreed.conf")
        if config["Daemon"].get("AutomaticUpdatePolicy") not in ("stage", "apply"):
            bad_rpm_ostreed_conf = True
    except configparser.Error, KeyError:
        bad_rpm_ostreed_conf = True

    if bad_rpm_ostreed_conf:
        status = FAIL
        note_text = _("Automatic system updates are disabled in /etc/rpm-ostreed.conf")
        notes.append(Note(note_text, FAIL))
        rec_lines = [
            note_text,
            _("To fix this, run:"),
            "$ run0 -i cp /usr/share/secureblue/etc/rpm-ostreed.conf /etc/rpm-ostreed.conf",
        ]
        recs.append("\n".join(rec_lines))

    yield Report(_("Ensuring automatic system updates are enabled"), status, notes=notes, recs=recs)


@audit
def audit_podman_auto_update():
    """Ensure podman automatic updates are enabled."""
    status = PASS
    note = None
    rec = None
    if not command_succeeds("systemctl", "is-enabled", "--quiet", "podman-auto-update.timer"):
        status = FAIL
        note = Note(_("{0} is disabled.").format("podman-auto-update.timer"), FAIL)
        rec_lines = [
            note.text,
            _("To enable it, run:"),
            "$ systemctl enable --now podman-auto-update.timer",
        ]
        rec = "\n".join(rec_lines)
    elif command_succeeds("systemctl", "is-failed", "--quiet", "podman-auto-update.service"):
        status = status.downgrade_to(WARN)
        note = Note(_("{0} has failed to run.").format("podman-auto-update.service"), WARN)

    yield Report(
        _("Ensuring {0} is enabled").format("podman-auto-update.timer"),
        status,
        notes=note,
        recs=rec,
    )


@audit
@depends_on("audit_container_userns")
def audit_podman_global_auto_update(state):
    """Ensure podman automatic updates are enabled globally."""
    status = PASS
    note = None
    rec = None
    if not command_succeeds(
        "systemctl", "--global", "is-enabled", "--quiet", "podman-auto-update.timer"
    ):
        status = FAIL
        note = Note(_("{0} is not enabled globally.").format("podman-auto-update.timer"), FAIL)
        rec_lines = [
            note.text,
            _("To enable it, run:"),
            "$ systemctl enable --global --now podman-auto-update.timer",
        ]
        rec = "\n".join(rec_lines)
    elif state["container_userns_enabled"] and command_succeeds(
        "systemctl", "--user", "is-failed", "--quiet", "podman-auto-update.service"
    ):
        status = status.downgrade_to(WARN)
        note = Note(_("{0} has failed to run.").format("podman-auto-update.service"), WARN)

    yield Report(
        _("Ensuring {0} is enabled globally").format("podman-auto-update.timer"),
        status,
        notes=note,
        recs=rec,
    )


@audit
def audit_brew_auto_update():
    """Ensure Homebrew automatic updates are enabled."""
    if not command_succeeds("command", "-v", "brew"):
        return
    status = PASS
    disabled_timers = []
    notes = []
    rec = None
    for unit in ("brew-update", "brew-upgrade"):
        timer = f"{unit}.timer"
        service = f"{unit}.service"
        if not command_succeeds("systemctl", "is-enabled", "--quiet", timer):
            status = FAIL
            disabled_timers.append(timer)
            notes.append(Note(_("{0} is not enabled.").format(timer), FAIL))
        elif command_succeeds("systemctl", "is-failed", "--quiet", service):
            status = status.downgrade_to(WARN)
            notes.append(Note(_("{0} has failed to run.").format(service), WARN))

    if disabled_timers:
        rec = "\n".join(
            (
                _("Automatic updates for Homebrew are not enabled."),
                _("To enable them, run:"),
                f"$ systemctl enable --now {' '.join(disabled_timers)}",
            )
        )

    yield Report(
        _("Ensuring automatic Homebrew updates are enabled"),
        status,
        notes=notes,
        recs=rec,
    )


@audit
@categorize(SKIP_IF_ROOT)
def audit_groups():
    """Check whether user is in known groups with security implications."""
    user_groups = frozenset(command_stdout("groups").split())

    if "wheel" in user_groups:
        rec_lines = [
            _("The current user is in the wheel group."),
            _("To set up a separate wheel account, run:"),
            "$ ujust create-admin",
        ]
        rec = "\n".join(rec_lines)
        status = FAIL
    else:
        rec = None
        status = PASS
    yield Report(_("Ensuring user is not a member of the wheel group"), status, recs=rec)

    username = getpass.getuser()
    known_groups = (username, "brewadmin", "usbguard", "wheel")
    root_equivalent_groups = ("docker", "libvirt", "lxd")
    dangerous_groups = {
        "systemd-journal": [
            _("This group allows the user to read system and kernel logs."),
            _("This might make it easier to exploit kernel vulnerabilities."),
        ],
        "linuxbrew": [
            _("This group allows the user to modify the Homebrew installation."),
        ],
        "input": [
            _("This group allows the user to read and inject input events."),
            _(
                "This includes reading passwords typed anywhere, "
                "including admin passwords into polkit prompts."
            ),
        ],
    }

    status = PASS
    notes = []
    recs = []
    for group in user_groups:
        remove_group_cmd = f"$ run0 -i usermod -rG {group} {username}"
        if group in known_groups:
            continue
        elif group in root_equivalent_groups:
            status = status.downgrade_to(FAIL)
            note = Note(_("The current user is in the group '{0}'.").format(group), FAIL)
            notes.append(note)
            rec_lines = [
                note.text,
                _("This allows privilege escalation to root."),
                _("To remove the user from this group, run:"),
                remove_group_cmd,
            ]
            recs.append("\n".join(rec_lines))
        elif group in dangerous_groups:
            status = status.downgrade_to(WARN)
            note = Note(_("The current user is in the group '{0}'.").format(group), WARN)
            notes.append(note)
            rec_lines = (
                [note.text]
                + dangerous_groups[group]
                + [_("To remove the user from this group, run:"), remove_group_cmd]
            )
            recs.append("\n".join(rec_lines))
        else:
            status = status.downgrade_to(WARN)
            note = Note(
                _("The current user is in the unrecognized group '{0}'.").format(group), WARN
            )
            notes.append(note)
            rec_lines = [
                note.text,
                _("Group memberships can grant additional privileges and may pose security risks."),
                _("You may want to consider removing the user from this group:"),
                remove_group_cmd,
            ]
            recs.append("\n".join(rec_lines))
    yield Report(
        _("Checking if user is in groups with security implications"),
        status,
        notes=notes,
        recs=recs,
    )


@audit
@depends_on("audit_signed_image")
def audit_xwayland(state):
    """Check whether xwayland is disabled."""
    match state["image"]:
        case Image.SILVERBLUE:
            de = _("GNOME")
            override_path = Path("/etc/systemd/user/org.gnome.Shell@user.service.d/override.conf")
        case Image.KINOITE:
            de = _("KDE Plasma")
            override_path = Path("/etc/systemd/user/plasma-kwin_wayland.service.d/override.conf")
        case Image.SERICEA:
            de = _("Sway")
            override_path = Path("/etc/sway/config.d/99-noxwayland.conf")
        case Image.COSMIC:
            de = _("COSMIC")
            override_path = Path("/etc/environment.d/99-noxwayland.conf")
        case _:
            return
    if override_path.is_file():
        status = PASS
        rec = None
    else:
        status = FAIL
        rec_lines = [
            _("Xwayland is enabled for {0}.").format(de),
            _("To disable it, run:"),
            "$ ujust set-xwayland off",
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring {0} is disabled for {1}").format("Xwayland", de), status, recs=rec)


@audit
@depends_on("audit_signed_image")
@categorize(SKIP_IF_ROOT)
def audit_thumbnailing(state):
    """Check whether thumbnailing is disabled."""
    thumbnailing_disabled = True
    match state["image"]:
        case Image.SILVERBLUE:
            de = _("GNOME")
            nautilus_thumbnails = command_stdout(
                "/usr/bin/gsettings",
                "get",
                "org.gnome.nautilus.preferences",
                "show-image-thumbnails",
            )

            gnome_thumbnails = command_stdout(
                "/usr/bin/gsettings",
                "get",
                "org.gnome.desktop.thumbnailers",
                "disable-all",
            )
            thumbnailing_disabled = nautilus_thumbnails == "'never'" and gnome_thumbnails == "true"
        case Image.KINOITE:
            de = _("KDE Plasma")
            config_dir = get_config_dir()
            dolphinrc_file = config_dir / "dolphinrc"
            if dolphinrc_file.exists():
                config = configparser.ConfigParser(delimiters=("=",), allow_unnamed_section=True)
                config.read(dolphinrc_file)
                thumbnail_plugins = config.get("PreviewSettings", "Plugins", fallback="")
                thumbnailing_disabled = thumbnail_plugins == ""
        case Image.SERICEA:
            de = _("Sway")
            if command_succeeds("systemctl", "is-enabled", "--quiet", "--user", "tumblerd.service"):
                thumbnailing_disabled = False
        case Image.COSMIC:
            de = _("COSMIC")
            status = INFO
            note = Note(_("COSMIC Files doesn't yet support disabling thumbnails."), INFO)
            yield Report(
                _("Ensuring thumbnailing is disabled for {0}").format(de), status, notes=note
            )
            return
        case _:
            return

    if thumbnailing_disabled:
        status = PASS
        rec = None
    else:
        status = FAIL
        rec_lines = [
            _("Thumbnailing is enabled for {0}.").format(de),
            _("To disable it, consult the following FAQ:"),
            "https://secureblue.dev/faq#thumbnailing",
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring thumbnailing is disabled for {0}").format(de), status, recs=rec)


@audit
@depends_on("audit_signed_image")
@categorize(SKIP_IF_ROOT)
def audit_gnome_extensions(state):
    """Ensure GNOME user extensions are not allowed to be installed."""
    if state["image"] != Image.SILVERBLUE:
        return
    allowed = command_stdout(
        "/usr/bin/gsettings",
        "get",
        "org.gnome.shell",
        "allow-extension-installation",
    )
    if allowed == "false":
        status = PASS
        rec = None
    else:
        status = FAIL
        rec_lines = [
            _("GNOME user extensions are enabled."),
            _("To disable this, run:"),
            "$ ujust toggle-gnome-extensions",
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring GNOME user extensions are disabled"), status, recs=rec)


@audit
def audit_selinux():
    """Ensure SELinux is in enforcing mode."""
    if command_stdout("getenforce") == "Enforcing":
        status = PASS
        rec = None
    else:
        status = FAIL
        rec_lines = [
            _("SELinux is in Permissive mode."),
            _("To set it to Enforcing mode, run:"),
            "$ run0 -i setenforce 1",
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring SELinux is in Enforcing mode"), status, recs=rec)


@audit
def audit_environment_file():
    """Ensure /etc/environment has not been modified."""
    env_file = "/etc/environment"
    status = PASS
    note = None
    rec = None
    try:
        if not filecmp.cmp("/usr/share/secureblue" + env_file, env_file):
            status = WARN
            note = Note(_("The file {0} has been modified.").format(env_file), WARN)
    except FileNotFoundError:
        status = WARN
        note = Note(_("The file {0} has been deleted.").format(env_file), WARN)
    except PermissionError:
        status = WARN
        note = Note(_("The file {0} cannot be read.").format(env_file), WARN)
    if status != PASS:
        rec_lines = [
            _("The file {0} has been modified.").format(env_file),
            _("To reset it, run:"),
            f"$ run0 -i cp -p /usr/share/secureblue{env_file} {env_file}",
        ]
        rec = "\n".join(rec_lines)
    yield Report(_("Ensuring no environment file overrides"), status, notes=note, recs=rec)


@audit
@depends_on("audit_signed_image")
def audit_kde_ghns(state):
    """Ensure KDE GHNS is disabled."""
    if state["image"] != Image.KINOITE:
        return
    status = FAIL
    note = None
    try:
        with open("/etc/xdg/kdeglobals", encoding="utf-8") as f:
            config = parse_config(f)
    except FileNotFoundError, PermissionError:
        status = WARN
        note = Note(
            _("The file {0} was not found or inaccessible.").format("/etc/xdg/kdeglobals"), WARN
        )
    else:
        if config.get("ghns") == "false":
            status = PASS
    if status == FAIL:
        rec_lines = [
            _("KDE GNHS is enabled."),
            _("To disable it, run:"),
            "$ ujust toggle-ghns",
        ]
        rec = "\n".join(rec_lines)
    else:
        rec = None
    yield Report(_("Ensuring KDE GHNS is disabled"), status, notes=note, recs=rec)


@audit
def audit_hardened_malloc():
    """Ensure hardened_malloc is set to be preloaded in place of the default system malloc."""
    ld_so_preload = "/etc/ld.so.preload"
    try:
        with open(ld_so_preload, encoding="utf8") as f:
            preloads = f.read().strip().split()
    except OSError as err:
        status = FAIL
        note = Note(_("{0} could not be read: {1}").format(ld_so_preload, err.strerror), FAIL)
    else:
        if preloads == ["libhardened_malloc.so", "libno_rlimit_as.so"]:
            status = PASS
            note = None
        elif "libhardened_malloc.so" in preloads:
            status = WARN
            note = Note(
                _("hardened_malloc is enabled, but {0} has been modified.").format(ld_so_preload),
                WARN,
            )
        elif "libhardened_malloc-light.so" in preloads:
            status = WARN
            note = Note(
                _("The '{0}' variant of hardened_malloc is enabled.").format("light"),
                WARN,
            )
        elif "libhardened_malloc-pkey.so" in preloads:
            status = WARN
            note = Note(_("The '{0}' variant of hardened_malloc is enabled.").format("pkey"), WARN)
        else:
            status = FAIL
            note = Note(_("hardened_malloc is not enabled."), FAIL)

    if status != PASS:
        rec_lines = [
            _("The file {0} has been modified or deleted.").format(ld_so_preload),
            _("To reset it and enable hardened_malloc, run:"),
            f"$ run0 -i cp -p /usr/share/secureblue{ld_so_preload} {ld_so_preload}",
        ]
        rec = "\n".join(rec_lines)
    else:
        rec = None

    yield Report(
        _("Ensuring hardened_malloc is set to be preloaded"),
        status,
        notes=note,
        recs=rec,
    )


@audit
def audit_secureboot():
    """Ensure secureboot is enabled."""
    note = None
    rec = None

    result = subprocess.run(
        ["/usr/bin/mokutil", "--sb-state"],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode == 0 and result.stdout.strip() == "SecureBoot enabled":
        status = PASS
    elif (
        "doesn't support Secure Boot" in result.stderr
        or "EFI variables are not supported" in result.stderr
    ):
        status = INFO
        note = Note(_("Your hardware does not support secure boot."), INFO)
        rec = (
            note.text
            + "\n"
            + _(
                "The system will be unable to verify that kernel modules are signed or the boot process."
            )
        )
    else:
        status = FAIL

    yield Report(_("Ensuring secure boot is enabled"), status, notes=note, recs=rec)


@audit
@categorize(SKIP_IF_ROOT)
def audit_bash_env_lockdown():
    """Ensure the current user's bash environment is locked down."""
    home_dir = Path.home()
    # lockdown now hardcodes this
    config_dir = home_dir / ".config"
    bash_env_paths = [
        home_dir / ".bashrc",
        home_dir / ".bash_profile",
        home_dir / ".profile",
        home_dir / ".bash_logout",
        home_dir / ".bash_login",
        home_dir / ".bashrc.d",
        config_dir / "bash_completion",
        config_dir / "environment.d",
    ]
    unlocked_files = []
    for path in bash_env_paths:
        if not path.exists() or (not path.is_file() and not path.is_dir()):
            unlocked_files.append(path)
        else:
            try:
                immutable = "i" in command_stdout("lsattr", "-d", path).split()[0]
            except subprocess.CalledProcessError:
                immutable = False
            if not immutable:
                unlocked_files.append(path)
    if unlocked_files:
        status = FAIL
        rec_lines = [
            _("Bash environment is not locked down."),
            _("The following files do not appear to be immutable or do not exist:"),
            *(str(path) for path in unlocked_files),
            _("To fix this, run:"),
            "$ ujust toggle-bash-environment-lockdown",
        ]
        rec = "\n".join(rec_lines)
    else:
        status = PASS
        rec = None
    yield Report(_("Ensuring current user's bash environment is locked down"), status, recs=rec)


@audit
def audit_print_services():
    """Check whether printing services are disabled."""
    status = PASS
    notes = []
    recs = []
    cups = "cups.service"
    cups_browsed = "cups-browsed.service"
    cups_status, cups_browsed_status = command_stdout(
        "systemctl", "is-enabled", cups, cups_browsed, check=False
    ).splitlines()

    match cups_status:
        case "enabled":
            status = status.downgrade_to(WARN)
            note = _("CUPS (the printing service) is enabled.")
            notes.append(Note(note, WARN))
            recs.append("\n".join([note, _("To fix this, run:"), "$ ujust set-cups off"]))
        case "disabled":
            status = status.downgrade_to(INFO)
            note = _("CUPS (the printing service) is disabled, but unmasked.")
            notes.append(Note(note, INFO))
            recs.append("\n".join([note, _("To fix this, run:"), "$ ujust set-cups off"]))
        case "masked" | "not-found":
            pass
        case _:
            status = status.downgrade_to(WARN)
            note = _("CUPS (the printing service) has unexpected status '{0}'.").format(cups_status)
            notes.append(Note(note, WARN))

    match cups_browsed_status:
        case "enabled":
            status = status.downgrade_to(FAIL)
            note = _("{0} is enabled.").format(cups_browsed)
            notes.append(Note(note, FAIL))
            recs.append(
                "\n".join(
                    [
                        note,
                        _("To fix this, run:"),
                        f"$ systemctl disable --now {cups_browsed}",
                        f"$ systemctl mask {cups_browsed}",
                    ]
                )
            )
        case "disabled":
            status = status.downgrade_to(WARN)
            note = _("{0} is disabled, but unmasked.").format(cups_browsed)
            notes.append(Note(note, WARN))
            recs.append(
                "\n".join(
                    [
                        note,
                        _("To fix this, run:"),
                        f"$ systemctl mask {cups_browsed}",
                    ]
                )
            )
        case "masked" | "not-found":
            pass
        case _:
            status = status.downgrade_to(FAIL)
            note = _("{0} has unexpected status '{1}'.").format(cups_browsed, cups_status)
            notes.append(Note(note, FAIL))

    yield Report(_("Ensuring printing services are disabled"), status, notes=notes, recs=recs)


@audit
def audit_webcam_module():
    """Ensure Webcam module is disabled."""
    webcam_mod_file = "/etc/modprobe.d/99-disable-webcam.conf"
    status = UNKNOWN
    rec = None
    note = None
    try:
        with open(webcam_mod_file, encoding="utf-8") as f:
            if "install uvcvideo /bin/false" in (line.strip() for line in f):
                if is_module_loaded("uvcvideo"):
                    status = INFO
                    rec = "\n".join(
                        [
                            _("Webcam module is blacklisted in {0} but is still enabled.").format(
                                webcam_mod_file
                            ),
                            _("To disable it, you must reboot."),
                        ]
                    )
                else:
                    status = PASS
    except FileNotFoundError:
        status = INFO
        rec = "\n".join(
            [
                _("Webcam module is enabled."),
                _("To disable it, run:"),
                "$ ujust set-webcam-modules off",
            ]
        )
    except PermissionError:
        note = Note(_("Unable to read file {0}.").format(webcam_mod_file), UNKNOWN)

    if status == INFO:
        note = Note(_("Webcam module is enabled."), INFO)

    yield Report(_("Checking whether webcam module is disabled"), status, notes=note, recs=rec)


@audit
@categorize("flatpak")
def audit_flatpak_remotes():
    """Audit flatpak remotes."""
    if not command_succeeds("command", "-v", "flatpak"):
        return

    remotes = command_stdout("flatpak", "remotes", "--columns=name,url,subset").splitlines()
    for remote in remotes:
        if not remote:
            continue
        name, url, subset = remote.split("\t")
        note = None
        if url not in [
            "https://dl.flathub.org/repo/",
            "https://dl.flathub.org/beta-repo/",
        ]:
            status = FAIL
            note = Note(_("{0} is configured with an unknown URL.").format(name), FAIL)
        elif subset != "verified":
            status = FAIL
            note = Note(_("{0} is not a verified flatpak repository.").format(name), FAIL)
        else:
            status = PASS
        yield Report(_("Auditing flatpak remote {0}").format(name), status, notes=note)


@audit
@categorize("flatpak", SKIP_IF_ROOT)
def audit_flatpak_browsers():
    """Ensure no web browsers are installed through Flatpak."""
    if not command_succeeds("command", "-v", "flatpak"):
        return

    status = PASS
    notes = []
    recs = []

    try:
        with open("/usr/share/secureblue/etc/bazaar/blocklist.yaml") as blocklist:
            blocked_browsers: list[str] = yaml.safe_load(blocklist)["blocklists"][0]["block"]

        flatpaks = set(
            command_stdout("flatpak", "list", "--app", "--columns=application").splitlines()
        )
        for app in sorted(flatpaks):
            if not app:
                continue
            if app in blocked_browsers:
                status = status.downgrade_to(FAIL)
                note = Note(
                    _("{0} is a web browser whose sandbox is degraded by Flatpak.").format(app),
                    FAIL,
                )
                notes.append(note)
                recs.append(
                    "\n".join([note.text, _("To uninstall it, run:"), f"$ flatpak uninstall {app}"])
                )
    except FileNotFoundError:
        status = UNKNOWN
        note = Note(_("Flatpak is installed, but the browser list could not be found."), UNKNOWN)
        notes.append(note)

    yield Report(
        _("Ensuring no web browsers are installed through Flatpak"), status, notes=notes, recs=recs
    )


@audit
@categorize("flatpak", SKIP_IF_ROOT)
def audit_bazaar_flatpak_auto_update():
    """Ensure Bazaar is running and has automatic updates enabled."""
    if not command_succeeds("command", "-v", "flatpak"):
        return

    status = PASS
    recs = []
    notes = []
    bazaar_running = (
        BAZAAR_APPID in command_stdout("flatpak", "ps", "--columns=application").splitlines()
    )
    auto_update_enabled = (
        command_stdout(
            "flatpak",
            "run",
            "--command=gsettings",
            BAZAAR_APPID,
            "get",
            BAZAAR_APPID,
            "auto-update",
            check=False,
        )
        == "true"
    )

    if not auto_update_enabled:
        status = FAIL
        note_string = _(
            "The auto-update setting must be enabled in Bazaar for Flatpaks to be automatically updated."
        )
        notes.append(Note(note_string, FAIL))
        rec_lines = [
            note_string,
            _("To resolve this, run:"),
            f"$ flatpak run --command=gsettings {BAZAAR_APPID} set {BAZAAR_APPID} auto-update true",
        ]
        recs.append("\n".join(rec_lines))

    if not bazaar_running:
        status = FAIL
        note_string = _("Bazaar must be running for Flatpaks to be automatically updated.")
        notes.append(Note(note_string, FAIL))
        rec_lines = [
            note_string,
            _(
                "To resolve this, start Bazaar and ensure that Bazaar's daemon is set to start on boot."
            ),
        ]
        recs.append("\n".join(rec_lines))

    yield Report(
        _("Ensuring Bazaar is running and has automatic updates enabled"),
        status,
        notes=notes,
        recs=recs,
    )


@audit
@depends_on("audit_modprobe", "audit_ptrace")
@categorize("flatpak", SKIP_IF_ROOT)
async def audit_flatpak_permissions(state):
    """Audit flatpak permissions."""
    if not command_succeeds("command", "-v", "flatpak"):
        return

    flatpaks = []
    for line in command_stdout(
        "flatpak", "list", "--app", "--columns=application,branch"
    ).splitlines():
        if not line:
            continue
        name, version = line.split("\t")
        flatpaks.append((name, version))
    flatpaks.sort()

    tasks = {}
    for name, version in flatpaks:
        coro = get_flatpak_permissions(name, version)
        tasks[(name, version)] = asyncio.create_task(coro, name=str((name, version)))
    # Yield flatpak permission reports in lexicographical order
    for name, version in flatpaks:
        perms_text = await tasks[(name, version)]
        perms = parse_flatpak_permissions(perms_text)
        flatpak_permissions_state = check_flatpak_permissions(
            name, perms, state["bluetooth_loaded"], state["ptrace_allowed"]
        )
        display_name = name if version == "stable" else f"{name} ({version})"
        report_text = _("Auditing {0}").format(display_name)
        yield Report(
            report_text,
            flatpak_permissions_state.status,
            notes=flatpak_permissions_state.notes,
            recs=flatpak_permissions_state.recs,
        )


###############################################################################
# Checks to be run go above this line.
###############################################################################


def handle_sigint(_sig, _frame):
    """Gracefully handle interrupt signal."""
    print_err("\n" + _("[Audit process interrupted. Exiting.]"))
    # Suppress output from exceptions in unfinished tasks
    sys.stderr = None
    sys.exit(1)


async def run_audit(
    audit: Audit, *, json: bool = False, width: int = 80, running_as_root: bool = False
) -> int:
    """Run the audit, either in a human-readable format or as JSON."""
    if running_as_root:
        print(_("CAUTION: Some checks skipped due to running as root."), file=sys.stderr)
        global_audit.skip.add(SKIP_IF_ROOT)

    if json:
        async for report_json in audit.run_json():
            print(report_json)
        return 0

    error_occurred = False
    async for check, err in audit.run(width=width):
        print_err("\n" + _("*** Error in check '{0}' ***").format(check.name))
        traceback.print_exception(err)
        print_err("\n" + _("*** Continuing... ***"))
        error_occurred = True

    if audit_flatpak_permissions.done:
        print(_("Use option '{0}' to skip flatpak recommendations.").format(bold("--skip flatpak")))

    if running_as_root:
        print(_("CAUTION: Some checks skipped due to running as root."), file=sys.stderr)

    if error_occurred:
        print_err("\n" + _("*** WARNING: Unexpected error occurred. ***"))

    return 1 if error_occurred else 0


async def main() -> int:
    """Main entry point. Parse command-line arguments and run audit."""
    signal.signal(signal.SIGINT, handle_sigint)
    parser = argparse.ArgumentParser(
        prog="ujust audit-secureblue",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=_("Audit secureblue configuration for security"),
        epilog=get_legend(),
    )
    # Translatable strings printed by argparse that we want to ensure are included in the PO files.
    _argparse_translatable_strings = (  # noqa: RUF100, F841
        _("usage: "),
        _("options"),
        _("show this help message and exit"),
    )
    parser.add_argument(
        "-i", "--ignore-config", action="store_true", help=_("ignore configuration file")
    )
    parser.add_argument("-j", "--json", action="store_true", help=_("display output as JSON"))
    parser.add_argument("-s", "--skip", default="", help=_("skip categories or individual checks"))
    args = parser.parse_args()

    if not args.ignore_config:
        global_audit.configure_from_file(CONFIG_FILE, ignore_missing=True)

    skip = args.skip.split(",") if args.skip else []
    for name in skip:
        global_audit.skip.add(name)

    return await run_audit(
        global_audit, json=args.json, width=get_width(), running_as_root=os.getuid() == 0
    )


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
