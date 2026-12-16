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
#   3. assembles the root file system tree with image/scripts/assemble-rootfs.sh
#      (image/files, the firewall rules and sysctl file generated from the
#      Python source, the update modules for the boot guard and the system
#      files step; the update bundle takes its system files from the same
#      tree) and copies image/config into the stage,
#   4. writes the pi-gen config with a throw-away password for the build user
#      (the stage locks that account), and
#   5. runs pi-gen's build-docker.sh.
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
# image/files, the generated firewall files and the vendored update modules.
# The release workflow takes the update bundle's system files from the same
# tree (ADR 0022).
"${repo_root}/image/scripts/assemble-rootfs.sh" "${stage}/01-files/rootfs"
cp -a "${repo_root}/image/config/." "${stage}/01-files/config/"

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

# pi-gen's build-docker.sh pulls its base image from Docker Hub, whose
# anonymous pulls fail from shared CI runners now and then. The same official
# image comes from the Amazon ECR Public mirror of the Docker library
# (PI_GEN_BASE_IMAGE overrides it).
base_image="${PI_GEN_BASE_IMAGE:-public.ecr.aws/docker/library/debian:bookworm}"
sed -i "s|--build-arg BASE_IMAGE=debian:bookworm|--build-arg BASE_IMAGE=${base_image}|" "${work_dir}/build-docker.sh"
grep -q -- "--build-arg BASE_IMAGE=${base_image}" "${work_dir}/build-docker.sh" \
    || { echo "could not set the base image in pi-gen's build-docker.sh" >&2; exit 1; }

cd "${work_dir}"
./build-docker.sh
