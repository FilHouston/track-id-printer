#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the Raspberry Pi OS Lite image with pi-gen (Docker build).
#
# Usage: image/build.sh [WORK_DIR]
#
# WORK_DIR (default: build/pi-gen in the repository, which is git-ignored)
# holds the pi-gen checkout. The script
#   1. clones pi-gen (branch PI_GEN_REF, default bookworm-arm64) if needed,
#   2. copies the custom stage image/pi-gen/stage-tip into it,
#   3. generates the firewall rules and sysctl file from the Python source and
#      copies src/track_id_printer/update/state.py for the boot guard,
#   4. copies image/files and image/config into the stage,
#   5. writes the pi-gen config with a throw-away password for the build user
#      (the stage locks that account), and
#   6. runs pi-gen's build-docker.sh.
# TIP_UPDATE_KEYS (optional) names a directory with the public keys <key_id>.pem
# that verify update bundles; without it the image accepts no update.
# The image ends up in WORK_DIR/deploy. Add the data partition afterwards with
# image/scripts/add-data-partition.sh.
#
# Requires: git, python3 (3.11 or newer), Docker, and the host tools pi-gen needs.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work_dir="${1:-${repo_root}/build/pi-gen}"
pi_gen_url="https://github.com/RPi-Distro/pi-gen.git"
pi_gen_ref="${PI_GEN_REF:-bookworm-arm64}"

if [[ ! -d ${work_dir}/.git ]]; then
    git clone --branch "${pi_gen_ref}" "${pi_gen_url}" "${work_dir}"
fi

stage="${work_dir}/stage-tip"
rm -rf "${stage}"
cp -a "${repo_root}/image/pi-gen/stage-tip" "${stage}"
mkdir -p "${stage}/01-files/rootfs" "${stage}/01-files/config"
cp -a "${repo_root}/image/files/." "${stage}/01-files/rootfs/"
cp -a "${repo_root}/image/config/." "${stage}/01-files/config/"

# Generated at build time from src/track_id_printer/network/firewall.py.
generated="$(mktemp -d)"
trap 'rm -rf "${generated}"' EXIT
python3 "${repo_root}/image/scripts/generate-firewall.py" "${generated}" > /dev/null
install -D -m 644 "${generated}/firewall.nft" \
    "${stage}/01-files/rootfs/etc/track-id-printer/firewall.nft"
install -D -m 644 "${generated}/90-track-id-printer.conf" \
    "${stage}/01-files/rootfs/etc/sysctl.d/90-track-id-printer.conf"

# The boot guard's state logic is the application's own module, copied verbatim
# (the file imports nothing from the package). It is installed on the read-only
# root next to boot-guard.py and imported from there, never from /data.
install -D -m 644 "${repo_root}/src/track_id_printer/update/state.py" \
    "${stage}/01-files/rootfs/usr/local/lib/track-id-printer/tip_update_state.py"

# Public keys that verify update bundles (ADR 0015): the directory named by
# TIP_UPDATE_KEYS holds <key_id>.pem files and is copied to the read-only root.
if [[ -n ${TIP_UPDATE_KEYS:-} ]]; then
    [[ -d ${TIP_UPDATE_KEYS} ]] || { echo "no such directory: ${TIP_UPDATE_KEYS}" >&2; exit 1; }
    keys_target="${stage}/01-files/rootfs/usr/local/share/track-id-printer/keys"
    mkdir -p "${keys_target}"
    cp "${TIP_UPDATE_KEYS}"/*.pem "${keys_target}/"
fi

# pi-gen config: the repository's file plus a random password that only exists
# for this build (pi-gen needs one when the first-boot rename is disabled).
cp "${repo_root}/image/pi-gen/config" "${work_dir}/config"
password="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
printf 'FIRST_USER_PASS=%s\n' "${password}" >> "${work_dir}/config"

# Stage 2 would export a stock Lite image as well.
touch "${work_dir}/stage2/SKIP_IMAGES"

cd "${work_dir}"
./build-docker.sh
