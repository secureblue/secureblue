#!/bin/bash

# SPDX-FileCopyrightText: Copyright 2025 Universal Blue
# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

if [[ ! -f "/usr/bin/rpm-ostree" ]]; then
    echo "This script does not support UKI systems yet."
    exit 1
fi

[[ "${UID}" -eq 0 ]] || { echo "This script must be run as root."; exit 1;}

echo "WARNING: This script will remove ALL currently configured FIDO2 LUKS unlock slots."
echo ""
echo "This script utilizes systemd-cryptenroll for removing FIDO2 unlock. You can review systemd-cryptenroll's manpage for more information." \
"This will modify your system and disable FIDO2 unlock of your LUKS partition! This script is designed to work with its corresponding secureblue" \
"FIDO2 enable script. If you manually enabled FIDO2 unlock, you may need to manually edit /etc/crypttab or restore a known good backup you may have created."
echo "This will not disable initramfs regeneration, since it may be in use for other reasons. You may configure it directly: rpm-ostree initramfs --help"
echo ""
echo "INFO: If no other non-FIDO2 slot is currently configured, script will fail. This is a safety precaution systemd-cryptenroll implements."
echo "WARNING: If you have not added an additional method, the recovery key will be the only available unlock method after this script is run."
read -p "Are you sure are good with this and want to disable FIDO2 unlock? (y/N): " -n 1 -r
echo
if [[ ! ${REPLY} =~ ^[Yy]$ ]]; then
    [[ "$0" = "${BASH_SOURCE[0]}" ]] && exit 1 || return 1 # handle exits from shell or function but don't exit interactive shell
fi

## Inspect Kernel Cmdline for rd.luks.uuid
RD_LUKS_UUID="$(xargs -n1 -a /proc/cmdline | grep rd.luks.uuid | cut -d = -f 2)"

# Check to make sure cmdline rd.luks.uuid exists
if [[ -z ${RD_LUKS_UUID:-} ]]; then
    printf "LUKS device not defined on Kernel Commandline.\n"
    printf "This is not supported by this script.\n"
    printf "Exiting...\n"
    exit 1
fi

# Check to make sure that the specified cmdline uuid exists.
if ! grep -q "${RD_LUKS_UUID}" <<< "$(lsblk)" ; then
    printf "LUKS device not listed in block devices.\n"
    printf "Exiting...\n"
    exit 1
fi

# Cut off the luks-
LUKS_PREFIX="luks-"
if grep -q ^"${LUKS_PREFIX}" <<< "${RD_LUKS_UUID}"; then
    DISK_UUID=${RD_LUKS_UUID#"${LUKS_PREFIX}"}
else
    echo "LUKS UUID format mismatch."
    echo "Exiting..."
    exit 1
fi

# Specify Crypt Disk by-uuid
CRYPT_DISK="/dev/disk/by-uuid/${DISK_UUID}"

# Check to make sure crypt disk exists
if [[ ! -L "${CRYPT_DISK}" ]]; then
    printf "LUKS device not listed in block devices.\n"
    printf "Exiting...\n"
    exit 1
fi

## Restore the crypttab
cp -a /etc/crypttab /etc/crypttab.working-before-disable-fido2
if [[ -f /etc/crypttab.known-good ]]; then
    echo "Restoring /etc/crypttab.known-good to original /etc/crypttab"
    mv /etc/crypttab.known-good /etc/crypttab
fi

## Wipe luks slot
if cryptsetup luksDump "${CRYPT_DISK}" | grep systemd-fido2 > /dev/null; then
    echo "Wiping systemd-fido2 from LUKS on ${CRYPT_DISK}"
    systemd-cryptenroll --wipe-slot=fido2 "${CRYPT_DISK}"
else
    echo "No systemd-fido2 found in LUKS to wipe"
fi

echo "FIDO2 unlock disabled."
