#!/usr/bin/env bash

set -euo pipefail

sudo systemctl stop rpm-ostreed-automatic.service rpm-ostreed-automatic.timer 2>/dev/null

sudo mokutil --timeout -1
echo 'The next line will prompt for a MOK password. Input "secureblue".'
sudo mokutil --import /root/akmods-secureblue.der
echo "At next reboot, the mokutil UEFI menu UI will be displayed (*QWERTY* keyboard input and navigation)."
echo 'Then, select "Enroll MOK", and input "secureblue" as the password.'

echo "Rebasing to securecore (secureblue CoreOS image)..."
sudo rpm-ostree rebase ostree-image-signed:docker://ghcr.io/secureblue/securecore-"${1}"

sed -i -e '/\/opt\/install-securecore.sh/d' "${HOME}/.bash_profile"
sudo rm -f /opt/install-securecore.sh \
    /root/akmods-secureblue.der \
    /etc/pki/containers/secureblue-2025.pub \
    /etc/containers/policy.json \
    /etc/containers/registries.d/secureblue.yaml \
    /etc/systemd/system/rpm-ostreed.service.d/coreos-containers-policy.conf

echo "Automatically rebooting in 5 seconds..."
sleep 5
sudo systemctl reboot
