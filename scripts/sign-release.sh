#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Sign the update bundle of a GitHub release offline (ADR 0015).
#
# Usage: scripts/sign-release.sh TAG [PRIVATE_KEY]
#
#   TAG          release tag, for example v0.1.0
#   PRIVATE_KEY  Ed25519 private key (PEM), default ~/tip-keys/tip-release-1.key
#
# The release workflow attaches track-id-printer-<version>.tipbundle.unsigned.
# This script downloads it, signs it with the private key on this computer,
# verifies the result against the public key the image carries, uploads
# track-id-printer-<version>.tipbundle with its SHA-256 file and removes the
# unsigned asset. The private key never leaves this computer.
#
# Requires: gh (logged in), openssl 3, python3 with this repository installed
# (pip install -e .), so that track-id-printer-bundle is on PATH.

set -euo pipefail

[[ $# -ge 1 && $# -le 2 ]] || { echo "usage: $0 TAG [PRIVATE_KEY]" >&2; exit 2; }
tag="$1"
key="${2:-${HOME}/tip-keys/tip-release-1.key}"
version="${tag#v}"

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
keys_dir="${repo_root}/image/files/usr/local/share/track-id-printer/keys"
name="track-id-printer-${version}.tipbundle"

[[ -f ${key} ]] || { echo "no such key: ${key}" >&2; exit 1; }
command -v track-id-printer-bundle > /dev/null \
    || { echo "track-id-printer-bundle not found: pip install -e ." >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT

gh release download "${tag}" --pattern "${name}.unsigned" --dir "${work}"
mv "${work}/${name}.unsigned" "${work}/${name}"
track-id-printer-bundle sign "${work}/${name}" --key "${key}"
track-id-printer-bundle verify "${work}/${name}" --keys-dir "${keys_dir}"
(cd "${work}" && sha256sum "${name}" > "${name}.sha256")

gh release upload "${tag}" --clobber "${work}/${name}" "${work}/${name}.sha256"
gh release delete-asset "${tag}" "${name}.unsigned" --yes
echo "signed bundle attached to ${tag}"
