# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build synthetic Pro DJ Link packets for tests.

The layouts follow publicly documented field offsets. Nothing here is copied
from a capture; every byte that is not set explicitly is zero.
"""

from __future__ import annotations

import ipaddress
import struct

MAGIC = b"Qspt1WmJOL"


_MIN_BUILD_LENGTH = 0xA4


def _frame(packet_type: int, length: int) -> bytearray:
    """Return a zeroed frame; short frames are built full-size and cut later."""
    data = bytearray(max(length, _MIN_BUILD_LENGTH))
    data[0:10] = MAGIC
    data[0x0A] = packet_type
    return data


def build_keep_alive(
    *,
    device_number: int = 2,
    name: str = "TEST-PLAYER",
    mac: str = "02:00:00:00:00:02",
    ip: str = "169.254.10.2",
    length: int = 0x36,
) -> bytes:
    """Return a keep-alive packet (port 50000)."""
    data = _frame(0x06, length)
    encoded = name.encode("ascii")[:20]
    data[0x0C : 0x0C + len(encoded)] = encoded
    data[0x24] = device_number
    data[0x26:0x2C] = bytes(int(part, 16) for part in mac.split(":"))
    data[0x2C:0x30] = ipaddress.IPv4Address(ip).packed
    return bytes(data[:length])


def build_player_status(
    *,
    device_number: int = 2,
    source_player: int = 2,
    slot: int = 3,
    track_type: int = 1,
    rekordbox_id: int = 1234,
    play_state: int = 3,
    on_air: bool = False,
    tempo_master: bool = False,
    play_flag: bool = True,
    pitch_raw: int = 0x100000,
    bpm_raw: int = 12800,
    beat_number_raw: int = 0xFFFFFFFF,
    length: int = 0xD4,
) -> bytes:
    """Return a player status packet (port 50002)."""
    data = _frame(0x0A, length)
    data[0x21] = device_number
    data[0x24] = device_number
    data[0x28] = source_player
    data[0x29] = slot
    data[0x2A] = track_type
    struct.pack_into(">I", data, 0x2C, rekordbox_id)
    data[0x7B] = play_state
    flags = 0
    if on_air:
        flags |= 0x08
    if tempo_master:
        flags |= 0x20
    if play_flag:
        flags |= 0x40
    data[0x89] = flags
    struct.pack_into(">I", data, 0x8C, pitch_raw)
    struct.pack_into(">H", data, 0x92, bpm_raw)
    struct.pack_into(">I", data, 0xA0, beat_number_raw)
    return bytes(data[:length])


def build_mixer_status(*, device_number: int = 33, length: int = 0x38) -> bytes:
    """Return a mixer status packet (port 50002)."""
    data = _frame(0x29, length)
    data[0x21] = device_number
    return bytes(data[:length])
