#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Smoke test for the built SD card image: boot its root file system in a
# systemd-nspawn container and run the first-time setup through the real web
# interface (fake hardware, no network, no Wi-Fi, no Bluetooth). Before the
# boot, the installed release gets a small signed system file (a drop-in for
# the service, signed with a throw-away key that only this copy of the image
# trusts); the test checks that tip-system-files.service installed it before
# the service started (ADR 0022).
#
# Usage: sudo scripts/boot-image-in-container.sh [--keep] IMAGE.img
#
#   --keep   leave the container running, also after a failure, for
#            manual inspection (machinectl
#            shell <name>); the work directory and loop device stay as well.
#            Stop it with: machinectl poweroff <name>
#
# The image is copied first; the input file is never modified. Needs root,
# systemd-container, curl, openssl and, on a non-arm64 host, qemu-user-static
# with the binfmt "F" flag. Environment: TIP_SMOKE_TMP (work directory parent, default
# /var/tmp; needs room for a copy of the image).

set -euo pipefail

keep=0
if [[ ${1:-} == --keep ]]; then
    keep=1
    shift
fi
if [[ $# -ne 1 || ! -f $1 ]]; then
    echo "usage: $0 [--keep] IMAGE.img" >&2
    exit 2
fi
if [[ $EUID -ne 0 ]]; then
    echo "must run as root (use sudo)" >&2
    exit 2
fi
for tool in losetup mount systemd-nspawn systemd-run machinectl nsenter curl journalctl python3 \
    openssl; do
    command -v "${tool}" > /dev/null || { echo "missing tool: ${tool}" >&2; exit 2; }
done

source_image="$(readlink -f "$1")"
machine="tip-smoke-$$"
unit="${machine}-nspawn"
work="$(mktemp -d "${TIP_SMOKE_TMP:-/var/tmp}/tip-smoke.XXXXXX")"
loop=""
log="${work}/console.log"
jar="${work}/cookies.txt"
port=8080

cleanup() {
    local status=$?
    set +e
    if [[ ${keep} -eq 1 ]]; then
        echo "kept: machine ${machine}, work directory ${work}, loop device ${loop}"
        echo "stop with: machinectl poweroff ${machine}; umount ${work}/data ${work}/root; losetup -d ${loop}; rm -rf ${work}"
        return
    fi
    if machinectl status "${machine}" > /dev/null 2>&1; then
        machinectl poweroff "${machine}" > /dev/null 2>&1
        for _ in $(seq 1 30); do
            machinectl status "${machine}" > /dev/null 2>&1 || break
            sleep 1
        done
        machinectl terminate "${machine}" > /dev/null 2>&1
    fi
    systemctl stop "${unit}.service" > /dev/null 2>&1
    systemctl reset-failed "${unit}.service" > /dev/null 2>&1
    umount "${work}/data" > /dev/null 2>&1
    umount "${work}/root" > /dev/null 2>&1
    [[ -n ${loop} ]] && losetup -d "${loop}" > /dev/null 2>&1
    rm -rf "${work}"
    return 0
}
trap cleanup EXIT

pass() { echo "PASS: $*"; }

fail() {
    echo "FAIL: $*" >&2
    echo "--- last 80 journal lines (track-id-printer, tip-action@) ---" >&2
    journalctl -M "${machine}" --no-pager -n 2000 2> /dev/null \
        | grep -E 'track-id-printer|tip-action@|system-files|python' | tail -n 80 >&2 || true
    echo "--- last 20 console lines ---" >&2
    tail -n 20 "${log}" >&2 2> /dev/null || true
    exit 1
}

# curl inside the container's network namespace.
leader() { machinectl show "${machine}" -p Leader --value; }
tipcurl() { nsenter -t "$(leader)" -n curl --silent --show-error --max-time 30 "$@"; }

# Extract the CSRF token of a page.
csrf_of() {
    sed -n 's/.*name="csrf_token" value="\([^"]*\)".*/\1/p' | head -n 1
}

wait_for() { # <timeout seconds> <description> <command...>
    local timeout=$1 what=$2
    shift 2
    local end=$((SECONDS + timeout))
    while ((SECONDS < end)); do
        if "$@" > /dev/null 2>&1; then
            return 0
        fi
        sleep 3
    done
    fail "timeout waiting for ${what}"
}

service_active() { systemctl -M "${machine}" is-active --quiet track-id-printer; }
web_answers() { tipcurl --output /dev/null "http://127.0.0.1:${port}/"; }

echo "copying the image (the input stays untouched)"
cp --sparse=always "${source_image}" "${work}/image.img"
loop="$(losetup -fP --show "${work}/image.img")"
mkdir "${work}/root" "${work}/data"
mount "${loop}p2" "${work}/root"
mount "${loop}p3" "${work}/data"

# System files of a release (ADR 0022): a drop-in for the service, carried by
# the installed release and signed with a throw-away key that only this copy
# of the image trusts. The boot step reads only format, version, key_id and
# system of the manifest.
release_link="$(readlink "${work}/data/current")" || fail "no current release in the image"
release_version="${release_link#releases/}"
release_dir="${work}/data/${release_link}"
drop_in="/etc/systemd/system/track-id-printer.service.d/90-smoke-system-files.conf"
openssl genpkey -algorithm ed25519 -out "${work}/smoke-key.pem" 2> /dev/null
openssl pkey -in "${work}/smoke-key.pem" -pubout \
    -out "${work}/root/usr/local/share/track-id-printer/keys/tip-smoke.pem"
mkdir -p "$(dirname "${release_dir}/system${drop_in}")"
printf '[Service]\nEnvironment=TIP_SMOKE_SYSTEM_FILES=applied\n' > "${release_dir}/system${drop_in}"
python3 -I - "${release_dir}" "${release_version}" "${drop_in}" << 'PY'
import hashlib
import json
import sys
from pathlib import Path

release, version, path = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
data = (release / "system" / path.lstrip("/")).read_bytes()
digest = hashlib.sha256(data).hexdigest()
entry = {"path": path, "size": len(data), "sha256": digest, "mode": "0644"}
manifest = {"format": 2, "name": "track-id-printer", "version": version, "key_id": "tip-smoke"}
manifest["system"] = [entry]
(release / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="ascii")
PY
openssl pkeyutl -sign -inkey "${work}/smoke-key.pem" -rawin \
    -in "${release_dir}/manifest.json" -out "${release_dir}/manifest.sig"
pass "signed system file staged for release ${release_version}"

# Read-only as on the device. The service makes it writable for every save
# from inside its own mount namespace (privileged-action data-rw).
mount -o remount,ro "${work}/data"
pass "image mounted (root: ${loop}p2, data: ${loop}p3)"

unit_file="${work}/root/etc/systemd/system/track-id-printer.service"
exec_line="$(grep -m1 '^ExecStart=' "${unit_file}")" || fail "no ExecStart in the unit"
# Fake hardware serves the web interface on 127.0.0.1:8080; no interface.
exec_line="$(sed -e 's/ --interface [^ ]*//' -e 's/$/ --fake-hardware/' <<< "${exec_line}")"
mkdir -p "${work}/root/etc/systemd/system/track-id-printer.service.d" \
    "${work}/root/etc/systemd/system/nftables.service.d"
printf '[Service]\nExecStart=\n%s\n' "${exec_line}" \
    > "${work}/root/etc/systemd/system/track-id-printer.service.d/container.conf"
# No netlink nft socket in the container; the unit requires nftables.service.
printf '[Service]\nExecStart=\nExecStart=/bin/true\n' \
    > "${work}/root/etc/systemd/system/nftables.service.d/container.conf"
pass "container drop-ins written"

systemd-run --quiet --unit="${unit}" --collect \
    --property=StandardOutput="file:${log}" --property=StandardError="file:${log}" \
    systemd-nspawn -q -b -M "${machine}" -D "${work}/root" --private-network \
    --bind="${work}/data:/data" --bind-ro=/dev/null:/boot/firmware/track-id-printer.txt
wait_for 600 "the machine to register" machinectl status "${machine}"
wait_for 600 "track-id-printer to become active" service_active
wait_for 300 "the web interface to answer" web_answers
pass "booted; track-id-printer active and the web interface answers"

# The release's system file was installed by tip-system-files.service, owned by
# root with mode 0644, and the service was started with it.
systemctl -M "${machine}" is-active --quiet tip-system-files.service \
    || fail "tip-system-files.service is not active"
[[ $(stat -c '%a %u %g' "${work}/root${drop_in}") == "644 0 0" ]] \
    || fail "${drop_in} is missing or not root:root 0644"
# The command substitution runs inside the container, hence the single quotes.
# shellcheck disable=SC2016
service_environment="$(systemd-run -M "${machine}" --pipe --wait -q /bin/sh -c \
    'tr "\0" "\n" < "/proc/$(systemctl show --property=MainPID --value track-id-printer)/environ"')"
grep -qx 'TIP_SMOKE_SYSTEM_FILES=applied' <<< "${service_environment}" \
    || fail "the service did not start with the release's system file"
pass "tip-system-files.service installed the release's signed drop-in before the service started"

# The Ethernet profile with the fixed link-local address is written at boot.
systemctl -M "${machine}" is-active --quiet tip-ethernet-profile \
    || fail "tip-ethernet-profile.service is not active"
grep -q '^address1=169\.254\.' \
    "${work}/root/etc/NetworkManager/system-connections/tip-ethernet.nmconnection" 2> /dev/null \
    || systemd-run -M "${machine}" --pipe --wait -q \
        grep -q '^address1=169\.254\.' /etc/NetworkManager/system-connections/tip-ethernet.nmconnection \
    || fail "the Ethernet profile has no fixed link-local address"
pass "tip-ethernet-profile active; the profile has a fixed link-local address"

# First-time setup through the real web interface.
rm -f "${jar}"
page="$(tipcurl -c "${jar}" -b "${jar}" -w '\n%{http_code}' "http://127.0.0.1:${port}/first-run")"
[[ ${page##*$'\n'} == 200 ]] || fail "GET /first-run returned ${page##*$'\n'}"
token="$(csrf_of <<< "${page}")"
[[ -n ${token} ]] || fail "no CSRF token on /first-run"
pass "GET /first-run: 200, CSRF token found"

test_password="smoke-test-password-1"
code="$(tipcurl -c "${jar}" -b "${jar}" --output "${work}/first-run.html" -w '%{http_code}' \
    --data-urlencode "csrf_token=${token}" --data-urlencode "password=${test_password}" \
    --data-urlencode "password_confirm=${test_password}" \
    --data-urlencode "wifi_country=DE" --data-urlencode "time_zone=Europe/Berlin" \
    "http://127.0.0.1:${port}/first-run")"
[[ ${code} == 302 ]] || fail "POST /first-run returned ${code}, expected 302"
pass "POST /first-run: 302"

page="$(tipcurl -c "${jar}" -b "${jar}" -w '\n%{http_code}' "http://127.0.0.1:${port}/system")"
[[ ${page##*$'\n'} == 200 ]] || fail "GET /system returned ${page##*$'\n'}"
token="$(csrf_of <<< "${page}")"
[[ -n ${token} ]] || fail "no CSRF token on /system"
code="$(tipcurl -c "${jar}" -b "${jar}" --output /dev/null -w '%{http_code}' \
    --data-urlencode "csrf_token=${token}" --data-urlencode "time_zone=Asia/Tokyo" \
    "http://127.0.0.1:${port}/system/time-zone")"
[[ ${code} == 302 ]] || fail "POST /system/time-zone returned ${code}, expected 302"
pass "POST /system/time-zone: 302"

# Setting the clock must not take the service down (its sandbox kills it on
# clock_settime; the clock is set by a privileged action). The container may
# refuse the new time; only the service has to keep running.
pid_before="$(systemctl -M "${machine}" show --property=MainPID --value track-id-printer)"
code="$(tipcurl -c "${jar}" -b "${jar}" --output /dev/null -w '%{http_code}' \
    --data-urlencode "csrf_token=${token}" \
    --data-urlencode "browser_time_ms=$(date +%s%3N)" \
    "http://127.0.0.1:${port}/system/clock")"
[[ ${code} == 302 ]] || fail "POST /system/clock returned ${code}, expected 302"
sleep 2
pid_after="$(systemctl -M "${machine}" show --property=MainPID --value track-id-printer)"
[[ ${pid_after} == "${pid_before}" ]] || fail "the service restarted after setting the clock"
pass "POST /system/clock: 302, service still running"

# The settings must survive a restart of the service.
systemctl -M "${machine}" restart track-id-printer
wait_for 300 "track-id-printer to become active again" service_active
settings="${work}/data/settings/settings.json"
python3 -I - "${settings}" << 'PY' || fail "settings.json does not hold the saved settings"
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    document = json.load(handle)
assert "schema_version" in document and "settings" in document, "top-level keys"


def find(node, key):
    """Collect every value stored under key, at any depth."""
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                yield value
            yield from find(value, key)
    elif isinstance(node, list):
        for item in node:
            yield from find(item, key)


settings = document["settings"]
assert "Asia/Tokyo" in find(settings, "time_zone"), "time_zone"
assert "DE" in find(settings, "wifi_country"), "wifi_country"
assert any(isinstance(v, str) and v for v in find(settings, "admin_password_hash")), "hash"
PY
pass "settings.json holds Asia/Tokyo, DE and a password hash after the restart"

mountinfo="$(systemd-run -M "${machine}" --pipe --wait -q grep ' /data ' /proc/1/mountinfo)"
# Last field group: super options.
super_options="${mountinfo##* }"
[[ ,${super_options}, == *,ro,* ]] || fail "/data is not read-only again (${super_options})"
pass "/data is read-only again"

echo "ALL STEPS PASSED"
