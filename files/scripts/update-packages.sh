#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

# Suppress updates to the following packages:
# * SELinux base policy, since that results in broken file contexts on atomic systems.
# * The kernel, since we'll install a custom kernel in a later step.
# * bootupd/grub/EFI packages to avoid /boot/bootupd-state.json getting out of sync.
dnf versionlock add kernel selinux-policy bootupd 'grub2-*' 'shim-*'

# Update packages that have been updated since the last base image build.
dnf upgrade -y --setopt=install_weak_deps=False

dnf versionlock clear
