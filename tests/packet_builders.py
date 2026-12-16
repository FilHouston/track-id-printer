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
    usb_state: int = 0,
    sd_state: int = 0,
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
    data[0x6F] = usb_state
    data[0x73] = sd_state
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


# --- Packets the device sends (port 50000) --------------------------------------------
#
# Written as one struct layout per packet type, independently of the field-by-field
# builders in the package, so that the two cross-check each other.


def _name20(name: str) -> bytes:
    return name.encode("ascii").ljust(20, b"\x00")


def _mac6(mac: str) -> bytes:
    return bytes(int(part, 16) for part in mac.split(":"))


def expected_hello(name: str) -> bytes:
    """Hello: type 0x0A, length 0x26."""
    return struct.pack(">10sBB20sBBHBB", MAGIC, 0x0A, 0, _name20(name), 1, 4, 0x26, 1, 0x40)


def expected_claim_stage_1(name: str, mac: str, counter: int) -> bytes:
    """Claim stage 1: type 0x00, length 0x2C, counter and MAC."""
    return struct.pack(
        ">10sBB20sBBHBB6s", MAGIC, 0x00, 0, _name20(name), 1, 3, 0x2C, counter, 1, _mac6(mac)
    )


def expected_claim_stage_2(name: str, mac: str, ip: str, number: int, counter: int) -> bytes:
    """Claim stage 2: type 0x02, length 0x32, IP, MAC, number, counter, self-assigned."""
    return struct.pack(
        ">10sBB20sBBH4s6sBBBB",
        MAGIC,
        0x02,
        0,
        _name20(name),
        1,
        3,
        0x32,
        ipaddress.IPv4Address(ip).packed,
        _mac6(mac),
        number,
        counter,
        1,
        1,
    )


def expected_claim_stage_3(name: str, number: int, counter: int) -> bytes:
    """Claim stage 3: type 0x04, length 0x26, number and counter."""
    return struct.pack(">10sBB20sBBHBB", MAGIC, 0x04, 0, _name20(name), 1, 3, 0x26, number, counter)


def expected_own_keep_alive(name: str, mac: str, ip: str, number: int) -> bytes:
    """Keep-alive as the device sends it: type 0x06, length 0x36."""
    return struct.pack(
        ">10sBB20sBBHBB6s4sBBBBBB",
        MAGIC,
        0x06,
        0,
        _name20(name),
        1,
        2,
        0x36,
        number,
        1,
        _mac6(mac),
        ipaddress.IPv4Address(ip).packed,
        2,
        0,
        0,
        0,
        1,
        0x64,
    )
