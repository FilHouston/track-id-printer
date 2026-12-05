# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The image's firewall and sysctl files are exactly what the Python module returns."""

from __future__ import annotations

from pathlib import Path

import pytest

from image_scripts import IMAGE_DIR, load_script
from track_id_printer.network.firewall import nftables_ruleset, sysctl_conf

generator = load_script(IMAGE_DIR / "scripts" / "generate-firewall.py", "tip_generate_firewall")


def test_generated_ruleset_equals_python_output(tmp_path: Path) -> None:
    nft_path, _ = generator.generate(tmp_path)
    assert nft_path.read_text(encoding="utf-8") == nftables_ruleset()


def test_generated_sysctl_equals_python_output(tmp_path: Path) -> None:
    _, sysctl_path = generator.generate(tmp_path)
    assert sysctl_path.read_text(encoding="utf-8") == sysctl_conf()


def test_generator_creates_missing_directory(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b"
    nft_path, sysctl_path = generator.generate(target)
    assert nft_path.parent == sysctl_path.parent == target
    assert nft_path.name == "firewall.nft"
    assert sysctl_path.name == "90-track-id-printer.conf"


def test_command_line_prints_written_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert generator.main([str(tmp_path)]) == 0
    printed = capsys.readouterr().out.split()
    assert printed == [str(tmp_path / "firewall.nft"), str(tmp_path / "90-track-id-printer.conf")]


def test_installed_nftables_conf_loads_the_generated_file() -> None:
    conf = (IMAGE_DIR / "files" / "etc" / "nftables.conf").read_text(encoding="utf-8")
    lines = [line for line in conf.splitlines() if line and not line.startswith("#")]
    # Reload-safe: declare the table, delete it, then load the generated definition.
    assert lines == [
        "table inet track_id_printer",
        "delete table inet track_id_printer",
        'include "/etc/track-id-printer/firewall.nft"',
    ]


def test_generated_ruleset_carries_the_ethernet_output_guard(tmp_path: Path) -> None:
    nft_path, _ = generator.generate(tmp_path)
    text = nft_path.read_text(encoding="utf-8")
    assert "chain output {" in text
    assert (
        'oifname "eth0" ip daddr 255.255.255.255 udp dport 50000 udp length { 46, 52, 58, 62 } '
        "accept" in text
    )
    assert 'oifname "eth0" udp dport { 50000, 50001, 50002, 123, 5353 } drop' in text
    assert 'oifname "eth0" udp sport 67 drop' in text


def test_avahi_announces_on_wifi_only() -> None:
    conf = (IMAGE_DIR / "files" / "etc" / "avahi" / "avahi-daemon.conf").read_text(encoding="utf-8")
    settings = dict(
        line.split("=", 1) for line in conf.splitlines() if "=" in line and not line.startswith("#")
    )
    assert settings["allow-interfaces"] == "wlan0"
    assert settings["deny-interfaces"] == "eth0"
    assert settings["enable-reflector"] == "no"
