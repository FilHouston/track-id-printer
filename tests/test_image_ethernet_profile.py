# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Ethernet profile with a fixed link-local address: unit, script and fallback keyfile.

The script is run for real with ``sh``; the inputs and the output path are
redirected to a temporary directory with the environment variables meant for
tests.
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from image_scripts import IMAGE_DIR

UNIT = IMAGE_DIR / "files" / "etc" / "systemd" / "system" / "tip-ethernet-profile.service"
SCRIPT = IMAGE_DIR / "files" / "usr" / "local" / "lib" / "track-id-printer" / "ethernet-profile"
IMAGE_KEYFILE = (
    IMAGE_DIR
    / "files"
    / "etc"
    / "NetworkManager"
    / "system-connections"
    / "tip-ethernet.nmconnection"
)
STAGE = IMAGE_DIR / "pi-gen" / "stage-tip"

needs_sh = pytest.mark.skipif(
    shutil.which("sh") is None or shutil.which("sha256sum") is None,
    reason="needs a POSIX shell and sha256sum",
)

ADDRESS = re.compile(r"^169\.254\.(\d{1,3})\.(\d{1,3})/16 \((\w[\w-]*)\)$")


def _values(key: str) -> list[str]:
    lines = UNIT.read_text(encoding="utf-8").splitlines()
    return [line.split("=", 1)[1] for line in lines if line.startswith(f"{key}=")]


def test_unit_runs_before_networkmanager_reads_its_profiles() -> None:
    assert _values("Type") == ["oneshot"]
    assert _values("RemainAfterExit") == ["yes"]
    assert _values("DefaultDependencies") == ["no"]
    assert set(_values("After")[0].split()) == {"local-fs.target", "tip-system-files.service"}
    assert set(_values("Before")[0].split()) == {
        "NetworkManager.service",
        "network-pre.target",
        "shutdown.target",
    }
    assert _values("Wants") == ["network-pre.target"]
    assert _values("Conflicts") == ["shutdown.target"]
    assert _values("ExecStart") == ["/usr/local/lib/track-id-printer/ethernet-profile"]
    assert _values("WantedBy") == ["NetworkManager.service"]


def test_unit_is_not_required_by_anything() -> None:
    # If it fails, the image's keyfile (DHCP only) stays and the network still comes up.
    assert not any(line.startswith(("Requires=", "RequiredBy=")) for line in _lines(UNIT))


def test_unit_is_hardened_but_may_write_the_profile_directory() -> None:
    assert _values("ProtectSystem") == ["strict"]
    assert _values("ReadWritePaths") == ["/etc/NetworkManager/system-connections"]
    assert _values("PrivateNetwork") == []
    assert _values("PrivateTmp") == []
    assert _values("NoNewPrivileges") == ["yes"]
    assert _values("ProtectHome") == ["yes"]
    assert _values("RestrictAddressFamilies") == ["AF_UNIX"]


def test_unit_and_script_are_installed_and_enabled() -> None:
    chroot = (STAGE / "02-system" / "00-run-chroot.sh").read_text(encoding="utf-8")
    assert "tip-ethernet-profile.service" in chroot
    files = (STAGE / "01-files" / "00-run.sh").read_text(encoding="utf-8")
    assert "track-id-printer/ethernet-profile" in files
    assert SCRIPT.stat().st_mode & stat.S_IXUSR


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _settings(text: str) -> list[str]:
    """The lines of a keyfile without comments and blank lines."""
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


class Profile:
    """One run of the script with its inputs in a temporary directory."""

    def __init__(
        self,
        directory: Path,
        *,
        serial: bytes | None = None,
        machine_id: bytes | None = None,
        mac: bytes | None = None,
    ) -> None:
        self.dir = directory
        self.output = directory / "out" / "tip-ethernet.nmconnection"
        self.dhcp_output = directory / "out" / "tip-ethernet-dhcp.nmconnection"
        self.env = {
            **os.environ,
            "TIP_SERIAL_FILE": str(directory / "serial-number"),
            "TIP_MACHINE_ID_FILE": str(directory / "machine-id"),
            "TIP_MAC_FILE": str(directory / "address"),
            "TIP_PROFILE_DIR": str(self.output.parent),
        }
        for name, content in (
            ("serial-number", serial),
            ("machine-id", machine_id),
            ("address", mac),
        ):
            if content is not None:
                (directory / name).write_bytes(content)

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603  # fixed program, the script of the image
            ["sh", str(SCRIPT)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
            env=self.env,
        )

    def address(self) -> tuple[str, str]:
        """Run the script and return the address (with prefix) and the kind of identity."""
        result = self.run()
        assert result.returncode == 0, result.stderr
        match = ADDRESS.match(result.stdout.strip())
        assert match, result.stdout
        octets = (int(match[1]), int(match[2]))
        assert all(1 <= octet <= 254 for octet in octets), result.stdout
        return f"169.254.{octets[0]}.{octets[1]}/16", match[3]


@needs_sh
def test_the_address_is_deterministic_and_in_range(tmp_path: Path) -> None:
    first = Profile(tmp_path, serial=b"10000000abcdef01\x00").address()
    assert first[1] == "serial"
    for _ in range(3):
        assert Profile(tmp_path, serial=b"10000000abcdef01\x00").address() == first


@needs_sh
def test_different_serials_give_different_addresses(tmp_path: Path) -> None:
    addresses = set()
    for number in range(20):
        serial = f"1000000000{number:06x}".encode() + b"\x00"
        address, kind = Profile(tmp_path, serial=serial).address()
        assert kind == "serial"
        addresses.add(address)
    # 20 draws from 64516 addresses; a collision here would point to a broken mapping.
    assert len(addresses) == 20


@needs_sh
def test_nul_bytes_and_a_newline_do_not_change_the_address(tmp_path: Path) -> None:
    plain = Profile(tmp_path, serial=b"abc123").address()
    assert Profile(tmp_path, serial=b"abc123\x00").address() == plain
    assert Profile(tmp_path, serial=b"abc\x00123\x00\x00").address() == plain
    assert Profile(tmp_path, serial=b"abc123\n").address() == plain


@needs_sh
def test_the_octets_are_mapped_to_1_through_254(tmp_path: Path) -> None:
    seen: set[int] = set()
    for number in range(300):
        address, _ = Profile(tmp_path, serial=f"s{number}".encode()).address()
        match = re.fullmatch(r"169\.254\.(\d+)\.(\d+)/16", address)
        assert match
        seen.update((int(match[1]), int(match[2])))
    assert min(seen) >= 1
    assert max(seen) <= 254
    assert len(seen) > 100  # spread over the range, not a constant


@needs_sh
def test_machine_id_is_used_without_a_serial_number(tmp_path: Path) -> None:
    # An empty serial file counts as missing, like a missing file.
    address, kind = Profile(
        tmp_path, serial=b"\x00\x00", machine_id=b"0123456789abcdef\n"
    ).address()
    assert kind == "machine-id"
    assert address == Profile(tmp_path, machine_id=b"0123456789abcdef\n").address()[0]


@needs_sh
def test_mac_address_is_used_without_serial_number_and_machine_id(tmp_path: Path) -> None:
    address, kind = Profile(tmp_path, mac=b"02:00:00:aa:bb:cc\n").address()
    assert kind == "mac"
    assert address.startswith("169.254.")


@needs_sh
def test_a_fixed_address_is_used_with_a_warning_if_nothing_is_known(tmp_path: Path) -> None:
    box = Profile(tmp_path)
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert "(fixed)" in result.stdout
    assert "fixed address" in result.stderr
    assert box.address()[1] == "fixed"


@needs_sh
def test_stdout_names_the_kind_but_not_the_serial(tmp_path: Path) -> None:
    result = Profile(tmp_path, serial=b"secretserial99").run()
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.strip().splitlines()) == 1
    assert "secretserial99" not in result.stdout + result.stderr
    assert "secretserial99" not in Profile(tmp_path, serial=b"secretserial99").output.read_text(
        encoding="utf-8"
    )


@needs_sh
def test_the_profile_is_private_and_replaced_atomically(tmp_path: Path) -> None:
    box = Profile(tmp_path, serial=b"abc")
    box.output.parent.mkdir()
    box.output.write_text("old\n", encoding="utf-8")
    box.output.chmod(0o644)
    assert box.run().returncode == 0
    assert stat.S_IMODE(box.output.stat().st_mode) == 0o600
    assert stat.S_IMODE(box.dhcp_output.stat().st_mode) == 0o600
    # No temporary file is left behind.
    assert sorted(path.name for path in box.output.parent.iterdir()) == [
        box.dhcp_output.name,
        box.output.name,
    ]
    assert "old" not in box.output.read_text(encoding="utf-8")


def _parse(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str  # type: ignore[assignment,method-assign]  # keys are case sensitive
    parser.read_string(path.read_text(encoding="utf-8"))
    return parser


_COMMON_CONNECTION: dict[str, str] = {
    "type": "ethernet",
    "interface-name": "eth0",
    "autoconnect": "true",
    "mdns": "0",
    "llmnr": "0",
}


@needs_sh
def test_the_fixed_address_profile_has_the_required_settings(tmp_path: Path) -> None:
    box = Profile(tmp_path, serial=b"abc")
    address, _ = box.address()
    parser = _parse(box.output)
    assert dict(parser["connection"]) == {
        "id": "tip-ethernet",
        "uuid": "3f3c23ea-f07a-41fc-b272-39be75f334ba",
        **_COMMON_CONNECTION,
        "autoconnect-priority": "0",
        "autoconnect-retries": "0",
    }
    # Method manual: NetworkManager 1.42 applies a static address next to
    # method auto only after DHCP succeeded, which never happens without a server.
    assert dict(parser["ipv4"]) == {"method": "manual", "address1": address}
    assert dict(parser["ipv6"]) == {"method": "disabled"}


@needs_sh
def test_the_dhcp_profile_is_tried_first_and_gives_up(tmp_path: Path) -> None:
    box = Profile(tmp_path, serial=b"abc")
    box.address()
    parser = _parse(box.dhcp_output)
    connection = dict(parser["connection"])
    assert connection == {
        "id": "tip-ethernet-dhcp",
        "uuid": connection["uuid"],
        **_COMMON_CONNECTION,
        "autoconnect-priority": "10",
        "autoconnect-retries": "1",
    }
    assert connection["uuid"] != "3f3c23ea-f07a-41fc-b272-39be75f334ba"
    assert dict(parser["ipv4"]) == {
        "method": "auto",
        "link-local": "1",
        "dhcp-timeout": "15",
        "may-fail": "false",
        "dhcp-send-hostname": "false",
    }
    assert dict(parser["ipv6"]) == {"method": "disabled"}
    fixed = _parse(box.output)
    assert int(parser["connection"]["autoconnect-priority"]) > int(
        fixed["connection"]["autoconnect-priority"]
    )


def test_the_fallback_keyfile_keeps_dhcp_from_failing() -> None:
    settings = _settings(IMAGE_KEYFILE.read_text(encoding="utf-8"))
    for line in ("autoconnect-retries=0", "dhcp-timeout=2147483647", "link-local=1"):
        assert line in settings
    assert "link-local=3" not in settings
