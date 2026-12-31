#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

# Clean up dnf caches
dnf clean all

# Clean up anything we can remove in runtime directories that shouldn't be part
# of the final container image.
find /boot /run /tmp /var -xdev -mindepth 1 -delete 2>/dev/null || true

# Run bootc linter checks. The var-tmpfiles check needs to be skipped because
# there are some directories in /var/cache that are temporarily mounted by
# BlueBuild, and those would cause that check to fail.
bootc container lint --fatal-warnings --no-truncate --skip var-tmpfiles
