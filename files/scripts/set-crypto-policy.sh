#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

sed -i -e 's/^DEFAULT$/FUTURE:RSA2048/' /usr/share/crypto-policies/default-config
update-crypto-policies --set FUTURE:RSA2048
