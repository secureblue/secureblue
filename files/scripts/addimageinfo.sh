#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2025 Universal Blue
# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

IMAGE_PRETTY_NAME="secureblue"
IMAGE_LIKE="fedora"
HOME_URL="https://github.com/secureblue/secureblue"
DOCUMENTATION_URL="https://secureblue.dev/"
SUPPORT_URL="https://github.com/secureblue/secureblue/issues"
BUG_SUPPORT_URL="https://github.com/secureblue/secureblue/issues"

sed --sandbox -Ei \
    -e "s|^VARIANT_ID=.*|VARIANT_ID=${IMAGE_NAME}|" \
    -e "s|^PRETTY_NAME=.*|PRETTY_NAME=\"${IMAGE_PRETTY_NAME} (powered by Fedora Remix Atomic)\"|" \
    -e "s|^NAME=.*|NAME=\"${IMAGE_PRETTY_NAME}\"|" \
    -e "s|^HOME_URL=.*|HOME_URL=\"${HOME_URL}\"|" \
    -e "s|^DOCUMENTATION_URL=.*|DOCUMENTATION_URL=\"${DOCUMENTATION_URL}\"|" \
    -e "s|^SUPPORT_URL=.*|SUPPORT_URL=\"${SUPPORT_URL}\"|" \
    -e "s|^BUG_REPORT_URL=.*|BUG_REPORT_URL=\"${BUG_SUPPORT_URL}\"|" \
    -e "s|^CPE_NAME=\"cpe:/o:[^:]*:[^:]*|CPE_NAME=\"cpe:/o:secureblue:${IMAGE_PRETTY_NAME,}|" \
    -e "s|^DEFAULT_HOSTNAME=.*|DEFAULT_HOSTNAME=\"${IMAGE_PRETTY_NAME,}\"|" \
    -e "s|^ID=.*|ID=\"${IMAGE_PRETTY_NAME,}\"|" \
    -e "s|^ID_LIKE=.*|ID_LIKE=\"${IMAGE_LIKE}\"|" \
    -e '$a\IMAGE_ID='"\"${IMAGE_NAME}\"" \
    -e '/^REDHAT_(BUGZILLA|SUPPORT)_PRODUCT(_VERSION)?=/d' \
    /usr/lib/os-release

if ! grep -q '^ID_LIKE=' /usr/lib/os-release; then
    sed --sandbox -i -e "/^ID=/a\ID_LIKE=\"${IMAGE_LIKE}\"" /usr/lib/os-release
fi

# Fix issues caused by ID no longer being fedora
sed -i -e 's/^EFIDIR=.*/EFIDIR="fedora"/' /usr/sbin/grub2-switch-to-blscfg
