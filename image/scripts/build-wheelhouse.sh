#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the wheelhouse for the device: the application wheel and every
# dependency as wheels for 64-bit ARM and CPython 3.11, the system Python of
# Raspberry Pi OS Bookworm. The result is the input of
# image/scripts/add-data-partition.sh and of `track-id-printer-bundle build`.
#
# Usage: image/scripts/build-wheelhouse.sh [OUT_DIR]
#
# OUT_DIR (default: build/wheelhouse in the repository, git-ignored) must not
# exist or be empty, so no stale wheel slips into a release.
#
# On a 64-bit ARM host with Python 3.11 (PYTHON, default python3.11) pip runs
# directly. Everywhere else it runs in the public container image
# python:3.11-slim-bookworm for linux/arm64 (Docker; on a non-ARM host also
# qemu-user-static with binfmt support).
#
# gpiozero and lgpio are not included: the image provides them as packages.
# The result is checked with image/scripts/check-wheelhouse.py.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
out_dir="${1:-${repo_root}/build/wheelhouse}"
python="${PYTHON:-python3.11}"
container_image="python:3.11-slim-bookworm"

if [[ -e ${out_dir} ]] && [[ -n $(ls -A "${out_dir}") ]]; then
    echo "${out_dir} is not empty; remove it first" >&2
    exit 1
fi
mkdir -p "${out_dir}"
out_dir="$(cd "${out_dir}" && pwd)"

if [[ $(uname -m) == aarch64 ]] && command -v "${python}" > /dev/null \
    && [[ $("${python}" -c 'import sys; print(sys.version_info[:2] == (3, 11))') == True ]]; then
    echo "building natively with ${python}"
    "${python}" -m pip wheel --disable-pip-version-check --wheel-dir "${out_dir}" "${repo_root}"
else
    echo "building in ${container_image} (linux/arm64)"
    docker run --rm --platform linux/arm64 \
        --user "$(id -u):$(id -g)" --env HOME=/tmp \
        --volume "${repo_root}:/src:ro" --volume "${out_dir}:/out" \
        "${container_image}" \
        sh -c 'mkdir /tmp/src \
            && tar -C /src --exclude=./.git --exclude=./.venv --exclude=./build -cf - . \
            | tar -C /tmp/src -xf - \
            && pip wheel --disable-pip-version-check --wheel-dir /out /tmp/src'
fi

python3 "${repo_root}/image/scripts/check-wheelhouse.py" "${out_dir}"
