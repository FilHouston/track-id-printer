#!/bin/bash -e
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

# Runs inside the chroot of the image.

# --- application user: no login, no home, only the groups it needs -------------------
getent group tip > /dev/null || groupadd --system tip
if ! id tip > /dev/null 2>&1; then
	useradd --system --gid tip --groups gpio,i2c,bluetooth,systemd-journal \
		--home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin tip
fi

# --- no login at all on a headless appliance -----------------------------------------
# The user that pi-gen creates only exists for the build: lock it and drop its
# passwordless sudo rule.
passwd --lock "${FIRST_USER_NAME:?}"
rm -f /etc/sudoers.d/010_pi-nopasswd

# --- remove what a quiet, read-only device does not need -----------------------------
# fake-hwclock: the time comes from the DS3231 (ADR 0008).
# dphys-swapfile: a swap file would live in RAM.
# nfs-common: media are read by the application's own NFS client, never mounted.
for package in fake-hwclock dphys-swapfile nfs-common triggerhappy; do
	if dpkg -s "${package}" > /dev/null 2>&1; then
		apt-get purge -y "${package}"
	fi
done

# --- services ------------------------------------------------------------------------
# Not wanted: SSH, the first-boot root resize (the data partition follows the
# root partition), package timers, serial consoles.
for unit in ssh.service resize2fs_once.service apt-daily.timer apt-daily-upgrade.timer \
	man-db.timer e2scrub_all.timer fstrim.timer; do
	systemctl disable "${unit}" 2> /dev/null || true
done
systemctl mask serial-getty@ttyAMA0.service serial-getty@ttyS0.service

systemctl enable nftables.service NetworkManager.service avahi-daemon.service \
	bluetooth.service tip-bluetooth-on.service \
	tip-boot-guard.service tip-boot-guard-watch.service tip-system-files.service \
	tip-rtc-load.service tip-wifi-off.service tip-log-save.service \
	tip-ethernet-profile.service track-id-printer.service

# --- mount point of the data partition (the partition is added after the build) ------
install -d -m 755 /data
