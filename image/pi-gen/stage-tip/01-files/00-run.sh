#!/bin/bash -e
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

# Host side of the stage (runs outside the chroot, ROOTFS_DIR is the target).
#
# image/build.sh fills this directory before the build:
#   rootfs/  image/files/ plus the generated firewall and sysctl files
#   config/  image/config/ (config.txt, cmdline.txt and fstab snippets)

cd "$(dirname "$0")"

if [ ! -d rootfs ] || [ ! -d config ]; then
	echo "rootfs/ and config/ are missing: run image/build.sh, not pi-gen directly" >&2
	exit 1
fi

# Files of the image. Ownership is root:root (pi-gen runs as root).
cp -a --no-preserve=ownership rootfs/. "${ROOTFS_DIR}/"

# NetworkManager ignores keyfiles that other users can read.
chmod 600 "${ROOTFS_DIR}/etc/NetworkManager/system-connections/tip-ethernet.nmconnection"
chmod 755 "${ROOTFS_DIR}/usr/local/lib/track-id-printer/privileged-action" \
	"${ROOTFS_DIR}/usr/local/lib/track-id-printer/boot-guard.py" \
	"${ROOTFS_DIR}/usr/local/lib/track-id-printer/system-files.py" \
	"${ROOTFS_DIR}/usr/local/lib/track-id-printer/save-previous-log" \
	"${ROOTFS_DIR}/usr/local/lib/track-id-printer/ethernet-profile" \
	"${ROOTFS_DIR}/usr/local/lib/track-id-printer/bin/hwclock" \
	"${ROOTFS_DIR}/usr/local/lib/track-id-printer/bin/iw"

# Boot configuration: append once.
config_txt="${ROOTFS_DIR}/boot/firmware/config.txt"
if ! grep -q '^dtoverlay=i2c-rtc,ds3231$' "${config_txt}"; then
	printf '\n' >> "${config_txt}"
	cat config/config.txt >> "${config_txt}"
fi

# No serial console, overlay root (the root= placeholder is filled in by the
# export step of pi-gen, like in the stock cmdline.txt).
install -m 644 config/cmdline.txt "${ROOTFS_DIR}/boot/firmware/cmdline.txt"

# /etc/fstab: the boot partition becomes read-only, the data partition is added.
fstab="${ROOTFS_DIR}/etc/fstab"
sed -i -E '\#[[:space:]]/boot/firmware[[:space:]]#s/(vfat[[:space:]]+)defaults([[:space:]])/\1defaults,ro\2/' "${fstab}"
if ! grep -Eq '/boot/firmware[[:space:]].*defaults,ro' "${fstab}"; then
	echo "could not make /boot/firmware read-only in ${fstab}" >&2
	exit 1
fi
if ! grep -q '^LABEL=tipdata' "${fstab}"; then
	cat config/fstab >> "${fstab}"
fi
