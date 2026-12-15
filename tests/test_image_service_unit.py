# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The sandbox of track-id-printer.service lets the programs it runs work."""

from __future__ import annotations

from image_scripts import IMAGE_DIR

UNIT = IMAGE_DIR / "files" / "etc" / "systemd" / "system" / "track-id-printer.service"


def _values(key: str) -> list[str]:
    lines = UNIT.read_text(encoding="utf-8").splitlines()
    return [line.split("=", 1)[1] for line in lines if line.startswith(f"{key}=")]


def test_capset_is_allowed_after_the_privileged_group_is_denied() -> None:
    # `ip` drops its inherited capabilities with capset; @privileged contains
    # capset, so it must be allowed again by a later line, or `ip` is killed and
    # the announcer never sees an address on eth0.
    filters = _values("SystemCallFilter")
    assert filters.index("~@privileged") < filters.index("capset")


def test_capabilities_stay_limited() -> None:
    assert _values("NoNewPrivileges") == ["yes"]
    assert _values("CapabilityBoundingSet") == ["CAP_NET_RAW CAP_NET_BIND_SERVICE"]
