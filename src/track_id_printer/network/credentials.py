# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Access point address, credentials receipt text and per-device password.

The access point uses the address that NetworkManager's ``ipv4.method shared``
hands out by default, fixed here so that it can be printed on the credentials
receipt and documented: ``10.42.0.1/24``. The web interface is served on port
80 of that address. On a known network the address is assigned by that network
and cannot be printed in advance.
"""

from __future__ import annotations

import secrets
from typing import Final

ACCESS_POINT_ADDRESS: Final = "10.42.0.1"
"""IPv4 address of the device on its own access point."""

ACCESS_POINT_PREFIX_LENGTH: Final = 24
"""Prefix length of the access point network (clients get 10.42.0.x)."""

ACCESS_POINT_CIDR: Final = f"{ACCESS_POINT_ADDRESS}/{ACCESS_POINT_PREFIX_LENGTH}"

WIFI_QR_CAPTION: Final = "Scan to join the network"
"""Caption above the Wi-Fi QR code on the credentials receipt."""

MIN_PASSWORD_LENGTH: Final = 12
"""Shortest access point password the settings allow (docs/settings.md)."""

# No characters that are easy to confuse when typed from a receipt (0/o, 1/l/i).
_PASSWORD_ALPHABET: Final = "abcdefghjkmnpqrstuvwxyz23456789"  # noqa: S105  # not a password
_PASSWORD_GROUPS: Final = 4
_PASSWORD_GROUP_LENGTH: Final = 4


def generate_access_point_password() -> str:
    """Return a random password such as ``h7kq-m2xe-9vtp-c4wd`` (about 78 bits)."""
    groups = (
        "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(_PASSWORD_GROUP_LENGTH))
        for _ in range(_PASSWORD_GROUPS)
    )
    return "-".join(groups)


def default_access_point_ssid(device_suffix: str) -> str:
    """Return the default network name ``track-id-printer-XXXX`` for a device.

    ``device_suffix`` is a per-device identifier; its last four characters are used.
    """
    return f"track-id-printer-{device_suffix[-4:].upper()}"


def wifi_qr_payload(ssid: str, password: str) -> str:
    """Return the Wi-Fi QR code text that phone cameras use to join a network.

    Format ``WIFI:T:WPA;S:<ssid>;P:<password>;;`` (WPA2 personal). Backslash,
    semicolon, comma, colon and double quote are escaped with a backslash.
    """
    return f"WIFI:T:WPA;S:{_escape_wifi(ssid)};P:{_escape_wifi(password)};;"


def _escape_wifi(text: str) -> str:
    for char in '\\;,:"':
        text = text.replace(char, "\\" + char)
    return text


def credentials_receipt_lines(
    ssid: str, password: str, address: str = ACCESS_POINT_ADDRESS
) -> tuple[str, ...]:
    """Return the text lines of the credentials receipt, top to bottom.

    The lines are plain text for the receipt renderer; an empty string is a
    blank line.
    """
    return (
        "Setup access",
        "",
        "Network",
        ssid,
        "",
        "Password",
        password,
        "",
        "Address",
        f"http://{address}",
    )
