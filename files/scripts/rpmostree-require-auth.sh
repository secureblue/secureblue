#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

# Remove custom Polkit rules for rpm-ostree that allow certain operations to be
# run by an unprivileged user without authentication.
rm /usr/share/polkit-1/rules.d/org.projectatomic.rpmostree1.rules
