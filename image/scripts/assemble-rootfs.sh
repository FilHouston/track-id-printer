#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Assemble the files the image adds to the root file system into one tree.
#
# Usage: image/scripts/assemble-rootfs.sh OUT_DIR
#
# OUT_DIR receives
#   - image/files,
#   - the firewall ruleset and sysctl file generated from
#     src/track_id_printer/network/firewall.py,
#   - verbatim copies of src/track_id_printer/update/state.py and
#     system_files.py under the names the boot guard and the system files step
#     import (they import nothing from the package; ADR 0015, ADR 0022).
#
# image/build.sh copies this tree into the image. The release workflow builds
# the update bundle from the same tree (track-id-printer-bundle build
# --system-root OUT_DIR), which takes the allow-listed system files from it
# (src/track_id_printer/update/system_files.py, ADR 0022). At the end the
# script lists those files and fails if one of them breaks the rules (mode,
# symbolic link, size).
#
# Requires: python3 (3.11 or newer).

set -euo pipefail

[[ $# -eq 1 ]] || { echo "usage: $0 OUT_DIR" >&2; exit 2; }
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
out="$1"

mkdir -p "${out}"
cp -a "${repo_root}/image/files/." "${out}/"

# Generated at build time from src/track_id_printer/network/firewall.py.
generated="$(mktemp -d)"
trap 'rm -rf "${generated}"' EXIT
python3 "${repo_root}/image/scripts/generate-firewall.py" "${generated}" > /dev/null
install -D -m 644 "${generated}/firewall.nft" "${out}/etc/track-id-printer/firewall.nft"
install -D -m 644 "${generated}/90-track-id-printer.conf" \
    "${out}/etc/sysctl.d/90-track-id-printer.conf"

# The boot guard's state logic and the system files logic are the
# application's own modules, copied verbatim. They are installed on the
# read-only root next to boot-guard.py and system-files.py and imported from
# there, never from /data.
install -D -m 644 "${repo_root}/src/track_id_printer/update/state.py" \
    "${out}/usr/local/lib/track-id-printer/tip_update_state.py"
install -D -m 644 "${repo_root}/src/track_id_printer/update/system_files.py" \
    "${out}/usr/local/lib/track-id-printer/tip_system_files.py"

echo "system files an update bundle carries from this tree:"
python3 -P "${repo_root}/src/track_id_printer/update/system_files.py" list "${out}"
