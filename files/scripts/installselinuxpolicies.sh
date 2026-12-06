#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2025-2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

sepol_version="$(rpm -q --qf '%{version}' selinux-policy)"
sepol_release="$(rpm -q --qf '%{release}' selinux-policy)"
cat >/etc/yum.repos.d/updates-archive-f44.repo <<'EOF'
[updates-archive-f44]
baseurl=https://fedoraproject-updates-archive.fedoraproject.org/fedora/44/$basearch/
enabled=0
gpgcheck=1
gpgkey=file:///usr/share/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-primary
includepkgs=selinux-policy-devel
EOF
sepol_devel_pkg="selinux-policy-devel-${sepol_version}-${sepol_release}"
dnf install -y --setopt=install_weak_deps=False \
    --enable-repo=updates-archive,updates-archive-f44 \
    "${sepol_devel_pkg}" || true
rm /etc/yum.repos.d/updates-archive-f44.repo

if ! rpm -q "${sepol_devel_pkg}" &>/dev/null; then
    echo "${sepol_devel_pkg} not found in Fedora repos; falling back to direct download from Koji."
    fedora_gpg_key_path="$(dnf repo info updates --json | jq -r '.[0].gpg_key.[0]')"
    rpmkeys --import "${fedora_gpg_key_path}"
    curl -fLsS --retry 5 -O \
        "https://kojipkgs.fedoraproject.org/packages/selinux-policy/${sepol_version}/${sepol_release}/noarch/${sepol_devel_pkg}.noarch.rpm"
    dnf install -y --setopt=install_weak_deps=False \
        --setopt=localpkg_gpgcheck=True "${sepol_devel_pkg}.noarch.rpm"
fi

policy_modules=(flatpakfull stdmalloc)

cil_policy_modules=(
    './selinux/flatpakfull/grant_systemd_flatpak_exec.cil'
    './selinux/ptrace/container-ptrace.cil'
    './selinux/sockets/secureblue_audit_sockets.cil'
    './selinux/sockets/secureblue_deny_alg_sockets.cil'
    './selinux/sockets/secureblue_deny_ipsec_sockets.cil'
    './selinux/sockets/secureblue_deny_obscure_sockets.cil'
    './selinux/sockets/secureblue_deny_packet_radio_sockets.cil'
    './selinux/sockets/secureblue_socket_utils.cil'
    './selinux/user_namespace/harden_container_userns.cil'
    './selinux/user_namespace/harden_userns.cil'
    './selinux/user_namespace/userns_deny_unconfined_relabels.cil'
    './selinux/user_namespace/trivalent_restricted_launch.cil'
)

for module in "${policy_modules[@]}"; do
    cd "./selinux/${module}"
    make -f /usr/share/selinux/devel/Makefile "${module}.pp"
    cd ../..
done

# Install at priority 300 to be higher-priority than policies from RPM packages
# (which are conventionally priority 200) but lower-priority than custom
# policies set by a local administrator (which default to priority 400).
semodule -v -X 300 -i ./selinux/*/*.pp "${cil_policy_modules[@]}"

restorecon -FRv /usr
