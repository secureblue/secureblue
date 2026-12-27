#!/usr/bin/python3 -Es

# SPDX-FileCopyrightText: Copyright 2026 The Secureblue Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Update system (with provenance verification)."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import assert_never

from shared.utils import BootcBackend, BootcImageRef, command_stdout, current_image_ref


def update_to_ref_composefs(current_ref: BootcImageRef, target_digest: str) -> None:
    args = [] if os.getuid() == 0 else ["/usr/bin/run0", "--via-shell"]
    args += [
        "/usr/bin/bootc",
        "switch",
        "--target-imgref",
        f"docker://{current_ref.with_tag()}",
        "--",
        current_ref.replace(digest=target_digest).with_digest(),
    ]
    subprocess.run(args, check=True)


def update_to_ref_ostree(target_digest: str) -> None:
    subprocess.run(
        ["/usr/bin/rpm-ostree", "deploy", "--disallow-downgrade", target_digest], check=True
    )
    if Path("/usr/libexec/secureblue/security-update-notification").is_file():
        subprocess.Popen(
            ["/usr/libexec/secureblue/security-update-notification"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def update_to_ref(current_ref: BootcImageRef, target_digest: str) -> None:
    """
    Update to the version of the image with the specified digest, while
    continuing to track the current image ref for future updates.
    """
    subprocess.run(
        [
            "/usr/libexec/secureblue/verify-provenance",
            current_ref.replace(digest=target_digest).with_tag_and_digest(),
        ],
        check=True,
    )

    print("You must be authorized as an administrator to trigger an update.")
    match BootcBackend.from_running():
        case BootcBackend.COMPOSEFS:
            subprocess.run(["/usr/bin/bootc", "upgrade"], check=True)
            # TODO: Switch to this after bootc >= 1.17.6 is available  # noqa: FIX002
            # update_to_ref_composefs(current_ref, target_digest)
        case BootcBackend.OSTREE:
            update_to_ref_ostree(target_digest)
        case _ as unreachable:
            assert_never(unreachable)


def get_update_digest(image_ref: BootcImageRef) -> str | None:
    """Get the digest of the image to update to, returning None if no update available."""
    current_digest = image_ref.digest
    target_digest = command_stdout("/usr/bin/oras", "resolve", "--", image_ref.with_tag())
    target_ref = image_ref.replace(digest=target_digest).with_digest()
    manifest_list = command_stdout("/usr/bin/skopeo", "inspect", "--raw", f"docker://{target_ref}")
    manifests = json.loads(manifest_list)["manifests"]
    if any(manifest["digest"] == current_digest for manifest in manifests):
        return None
    return target_digest


def main() -> int:
    try:
        current_ref = current_image_ref()
        target_digest = get_update_digest(current_ref)
        if target_digest is None:
            if current_ref.staged:
                print("No further update available. Reboot to deploy staged update.")
            else:
                print("No update available.")
            return 0
        update_to_ref(current_ref, target_digest)
        return 0
    except subprocess.CalledProcessError:
        print("\nUpdate failed. For troubleshooting, see: https://secureblue.dev/faq#failed-update")
        return 1


if __name__ == "__main__":
    sys.exit(main())
