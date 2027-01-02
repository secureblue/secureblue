#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

# Temporarily pin atheros-firmware until this issue is fixed:
# https://bugzilla.redhat.com/show_bug.cgi?id=2609989
if rpm -q atheros-firmware &>/dev/null; then
    dnf install -y --repo=updates-archive --setopt=install_weak_deps=False atheros-firmware-20261124
    dnf versionlock add atheros-firmware
fi
