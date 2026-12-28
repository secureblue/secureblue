#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

readonly fedora_version=45

# Remove downloaded mirror list only on success
cleanup() {
    local status="$?"
    if ((status == 0)); then
        rm -f "${mirror_list}"
    fi
    exit "${status}"
}

if [[ -f "${1-}" ]]; then
    mirror_list=$(realpath "$1")
elif [[ -n "${1-}" ]]; then
    printf 'Error: file "%s" not found or not a regular file.\n' "$1" >&2
    exit 1
else
    # Download webpage with a complete list of Fedora mirrors
    mirror_list=$(mktemp --tmpdir 'fedora-mirror-list-XXXXXXXXXX.html')
    trap 'cleanup' EXIT
    curl -fLsS -o "${mirror_list}" \
        "https://mirrormanager.fedoraproject.org/mirrors/Fedora/${fedora_version}?page_size=500"
fi

cd "${0%/*}"
cd "$(git rev-parse --show-toplevel)"

# Parse the HTML for all US or CA mirrors that support HTTPS, extract the
# domain names, append :443 to the end of each line, sort the list, and edit it
# into runner-allowed-endpoints.txt
xpath='
    //tr[@class="mirror-row" and (./td[1]="US" or ./td[1]="CA")]
    /td[4]
    //li[contains(text(), "Fedora Linux")]
    /a[contains(text(), "https")]
    /@href
'
xmllint --html --xpath "${xpath}" "${mirror_list}" |
    sed -E -e 's@^[[:blank:]]*href="https://([^/]+)/.*@\1:443@' |
    LC_ALL=C sort -u |
    sed -n -i \
        -e '0,/^### BEGIN FEDORA MIRROR LIST ###$/p' \
        -e '/^### BEGIN FEDORA MIRROR LIST ###$/r/dev/stdin' \
        -e '/^### END FEDORA MIRROR LIST ###$/,$p' \
        .github/workflows/runner-allowed-endpoints.txt

tools/sync_runner_allowed_endpoints.py
