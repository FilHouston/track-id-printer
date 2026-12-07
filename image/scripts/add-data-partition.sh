#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Append the data partition to a finished pi-gen image and, optionally, install
# a first release into it.
#
# pi-gen creates only the boot and root partitions, so the third partition
# (ext4, label "tipdata", mounted at /data, see image/config/fstab) is added
# afterwards. Without it a fresh device would have no application to start.
#
# Usage (as root):
#   image/scripts/add-data-partition.sh IMAGE [WHEELHOUSE VERSION]
#
#   IMAGE       the .img file from pi-gen (not compressed)
#   WHEELHOUSE  directory with the application wheel and every dependency as
#               aarch64 wheels (the same files an update bundle carries; not
#               gpiozero and lgpio, which the image provides as packages)
#   VERSION     release name for /data/releases/<VERSION>
#
# Environment: DATA_SIZE_MIB (default 1536) size of the data partition.
#
# Requires: losetup, sfdisk, mkfs.ext4, mount, chroot; for a wheelhouse on a
# non-ARM host also qemu-user-static with binfmt support.

set -euo pipefail

data_size_mib="${DATA_SIZE_MIB:-1536}"

usage() {
    echo "usage: $0 IMAGE [WHEELHOUSE VERSION]" >&2
    exit 2
}

[[ $# -eq 1 || $# -eq 3 ]] || usage
image="$1"
wheelhouse="${2:-}"
version="${3:-}"

[[ $(id -u) -eq 0 ]] || { echo "must run as root" >&2; exit 1; }
[[ -f ${image} ]] || { echo "no such image: ${image}" >&2; exit 1; }
if [[ -n ${wheelhouse} ]]; then
    [[ -d ${wheelhouse} ]] || { echo "no such directory: ${wheelhouse}" >&2; exit 1; }
    [[ ${version} =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || { echo "invalid version: ${version}" >&2; exit 1; }
fi

loop_device=""
work_dir="$(mktemp -d)"

cleanup() {
    set +e
    for mount_point in "${work_dir}/root/mnt/wheelhouse" "${work_dir}/root/proc" \
        "${work_dir}/root/data" "${work_dir}/root"; do
        mountpoint -q "${mount_point}" && umount "${mount_point}"
    done
    [[ -z ${loop_device} ]] || losetup --detach "${loop_device}"
    rm -rf "${work_dir}"
}
trap cleanup EXIT

# Only append once.
if [[ $(sfdisk --json "${image}" | grep -c '"node"') -ne 2 ]]; then
    echo "expected exactly two partitions in ${image}" >&2
    exit 1
fi

# The new partition starts behind the last one, aligned to 1 MiB. sfdisk's
# default start is the first free gap, which on pi-gen images is the space in
# front of the boot partition.
last_end="$(sfdisk --dump "${image}" | awk '
    function field(name,    value) {
        if (!match($0, name "= *[0-9]+")) return -1
        value = substr($0, RSTART, RLENGTH); gsub(/[^0-9]/, "", value); return value + 0
    }
    /start=/ { end = field("start") + field("size"); if (end > max) max = end }
    END { print max + 0 }')"
[[ ${last_end} =~ ^[0-9]+$ && ${last_end} -gt 0 ]] || { echo "cannot read the partition table of ${image}" >&2; exit 1; }
data_start=$(( (last_end + 2047) / 2048 * 2048 ))

truncate --size="$(( data_start * 512 ))" "${image}"
truncate --size="+${data_size_mib}M" "${image}"
# Size defaults to "rest of the image".
echo "${data_start},,83" | sfdisk --append --no-reread "${image}"

loop_device="$(losetup --find --show --partscan "${image}")"
boot_device="${loop_device}p1"
root_device="${loop_device}p2"
data_device="${loop_device}p3"
[[ -b ${data_device} ]] || { echo "partition 3 did not appear on ${loop_device}" >&2; exit 1; }

# No reserved blocks; the journal stays, updates must survive power loss.
mkfs.ext4 -q -L tipdata -m 0 "${data_device}"

mkdir -p "${work_dir}/root"
mount "${root_device}" "${work_dir}/root"
mount "${data_device}" "${work_dir}/root/data"

# The image decides which numeric ids "tip" has.
tip_ids="$(awk -F: '$1 == "tip" { print $3 ":" $4 }' "${work_dir}/root/etc/passwd")"
[[ -n ${tip_ids} ]] || { echo "user tip not found in the image" >&2; exit 1; }

data="${work_dir}/root/data"
install -d -m 0755 -o "${tip_ids%%:*}" -g "${tip_ids##*:}" "${data}/releases"
install -d -m 0700 -o "${tip_ids%%:*}" -g "${tip_ids##*:}" "${data}/settings" "${data}/settings/assets"
chown "${tip_ids}" "${data}"
chmod 0755 "${data}"

if [[ -n ${wheelhouse} ]]; then
    # The virtual environment contains absolute paths, so it is built at its
    # final location (/data/releases/<version>) inside the image.
    if [[ $(uname -m) != aarch64 ]]; then
        qemu="$(command -v qemu-aarch64-static)" || { echo "qemu-aarch64-static is missing" >&2; exit 1; }
        install -D -m 0755 "${qemu}" "${work_dir}/root${qemu}"
    fi
    mount --types proc proc "${work_dir}/root/proc"
    mkdir -p "${work_dir}/root/mnt/wheelhouse"
    mount --bind --read-only "${wheelhouse}" "${work_dir}/root/mnt/wheelhouse"

    release="/data/releases/${version}"
    # --system-site-packages: gpiozero and lgpio come from the image's packages
    # (python3-gpiozero, python3-lgpio), exactly as for a release installed by
    # update/apply.py (ADR 0015). The wheelhouse must not contain them.
    chroot "${work_dir}/root" /usr/bin/python3 -m venv --system-site-packages "${release}/venv"
    # The glob is expanded here on the host, so list the wheels by their path
    # inside the chroot.
    wheels=()
    for wheel in "${wheelhouse}"/*.whl; do
        [[ -f ${wheel} ]] && wheels+=("/mnt/wheelhouse/$(basename "${wheel}")")
    done
    [[ ${#wheels[@]} -gt 0 ]] || { echo "no wheels in ${wheelhouse}" >&2; exit 1; }
    chroot "${work_dir}/root" "${release}/venv/bin/python" -m pip install \
        --no-index --no-deps --ignore-installed --find-links /mnt/wheelhouse "${wheels[@]}"
    touch "${data}/releases/${version}/COMPLETE"
    ln -s "releases/${version}" "${data}/current"
    chown -R "${tip_ids}" "${data}/releases"
    chown -h "${tip_ids}" "${data}/current"
fi

sync
echo "added /data (label tipdata, ${data_size_mib} MiB) to ${image}"
# The boot partition is only listed to make clear which devices belong to the image.
echo "partitions: ${boot_device} ${root_device} ${data_device}"
