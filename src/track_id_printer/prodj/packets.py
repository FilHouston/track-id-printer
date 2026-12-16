# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parse the Pro DJ Link packets the device listens to, and build the few it sends.

Every function is pure. The parsers take the payload of one UDP datagram and
return an immutable snapshot, or ``None`` if the datagram is not a packet we
understand. Input from the network is untrusted, so no parser raises on
malformed data.

Packets parsed:

* keep-alive packets on port 50000, which every device sends about every 1.5 s
  to announce its device number, name and addresses;
* player status packets on port 50002, sent several times per second by each
  player;
* mixer status packets on port 50002, used only to learn that a link-capable
  mixer is present.

Packets built (see :mod:`track_id_printer.prodj.announcer`): the hello and the
three device-number claim stages, and the keep-alive, all for port 50000 and
only for a virtual device number in :data:`VIRTUAL_DEVICE_NUMBERS`. Nothing in
this module can build a beat, status, tempo-master or sync packet.

All multi-byte fields are big-endian.
"""

from __future__ import annotations

import enum
import ipaddress
import struct
from dataclasses import dataclass, field
from typing import Final

MAGIC: Final = b"Qspt1WmJOL"
"""Ten bytes at the start of every Pro DJ Link packet."""

KEEP_ALIVE_PORT: Final = 50000
BEAT_PORT: Final = 50001
STATUS_PORT: Final = 50002

MIXER_DEVICE_NUMBER_MIN: Final = 33
"""Mixers use device numbers from 33 upwards; players use small numbers."""

MAX_DATAGRAM_SIZE: Final = 2048
"""Larger datagrams are not Pro DJ Link packets and are ignored."""

_TYPE_OFFSET: Final = 0x0A


class PacketType(enum.IntEnum):
    """Packet type byte at offset 0x0A."""

    KEEP_ALIVE = 0x06
    PLAYER_STATUS = 0x0A
    MIXER_STATUS = 0x29


class TrackSlot(enum.IntEnum):
    """Where the loaded track comes from."""

    EMPTY = 0
    CD = 1
    SD = 2
    USB = 3
    REKORDBOX = 4


class TrackType(enum.IntEnum):
    """Kind of the loaded track."""

    NONE = 0
    REKORDBOX = 1
    UNANALYZED = 2
    CD_DIGITAL_AUDIO = 5


class PlayState(enum.IntEnum):
    """Play state reported by a player."""

    NO_TRACK = 0
    LOADING = 2
    PLAYING = 3
    LOOPING = 4
    PAUSED = 5
    PAUSED_AT_CUE = 6
    CUE_PLAYING = 7


class MediumState(enum.IntEnum):
    """State of a player's own USB or SD slot, as its status packets report it.

    Other values occur while a medium is being mounted or ejected; they say
    nothing certain and are ignored.
    """

    MOUNTED = 0
    EMPTY = 4


MEDIA_SLOTS: Final = frozenset({TrackSlot.SD, TrackSlot.USB})
"""Slots whose media carry a rekordbox export that can be read over NFS."""

PLAYING_STATES: Final = frozenset({PlayState.PLAYING, PlayState.LOOPING})
"""States that count as "playing" for track selection (ADR 0013).

Holding the cue button (``CUE_PLAYING``) is a preview, not playback.
"""

# Keep-alive layout.
_KA_MIN_LENGTH: Final = 0x36
_KA_NAME: Final = slice(0x0C, 0x0C + 20)
_KA_DEVICE_NUMBER: Final = 0x24
_KA_MAC: Final = slice(0x26, 0x26 + 6)
_KA_IP: Final = slice(0x2C, 0x2C + 4)

# Player status layout.
_PS_MIN_LENGTH: Final = 0x94
_PS_DEVICE_NUMBER: Final = 0x21
_PS_SOURCE_PLAYER: Final = 0x28
_PS_SLOT: Final = 0x29
_PS_TRACK_TYPE: Final = 0x2A
_PS_REKORDBOX_ID: Final = 0x2C
_PS_USB_STATE: Final = 0x6F
_PS_SD_STATE: Final = 0x73
_PS_PLAY_STATE: Final = 0x7B
_PS_FLAGS: Final = 0x89
_PS_PITCH: Final = 0x8C
_PS_BPM: Final = 0x92
_PS_BEAT_NUMBER: Final = 0xA0

_FLAG_ON_AIR: Final = 0x08
_FLAG_TEMPO_MASTER: Final = 0x20
_FLAG_PLAY: Final = 0x40

_PITCH_NEUTRAL: Final = 0x100000
_BPM_UNKNOWN: Final = 0xFFFF
_BEAT_NUMBER_UNKNOWN: Final = 0xFFFFFFFF

# Mixer status layout.
_MS_MIN_LENGTH: Final = 0x22
_MS_DEVICE_NUMBER: Final = 0x21


@dataclass(frozen=True, slots=True)
class KeepAlive:
    """A device announcing itself on the network."""

    device_number: int
    name: str
    mac: str
    ip: ipaddress.IPv4Address
    sender: ipaddress.IPv4Address | None = field(default=None, compare=False)
    """Source address of the datagram, set by the listener; ``None`` if unknown.

    The ``ip`` field comes from the payload and is not trustworthy on its own.
    """

    @property
    def is_mixer(self) -> bool:
        """Whether the device number is in the mixer range."""
        return self.device_number >= MIXER_DEVICE_NUMBER_MIN


@dataclass(frozen=True, slots=True)
class PlayerStatus:
    """State of one player at the time the packet was sent.

    Raw protocol values are kept as integers so that values unknown to this
    module are not lost; the properties interpret them.
    """

    device_number: int
    track_source_player: int
    track_slot: int
    track_type: int
    rekordbox_id: int
    play_state: int
    on_air: bool
    tempo_master: bool
    play_flag: bool
    pitch: float
    """Playback speed factor; 1.0 is neutral, 1.08 is +8 %."""
    bpm: float | None
    """Track tempo before pitch, or ``None`` if the player reports none."""
    beat_number: int | None
    """Beat counted from the start of the track, if the player reports it."""
    packet_length: int
    usb_state: int = MediumState.MOUNTED
    """Raw state of the player's own USB slot (see :class:`MediumState`)."""
    sd_state: int = MediumState.MOUNTED
    """Raw state of the player's own SD slot (see :class:`MediumState`)."""

    @property
    def is_playing(self) -> bool:
        """Whether the player is actually playing (not paused, cueing or loading)."""
        return self.play_flag and self.play_state in PLAYING_STATES

    @property
    def is_loading(self) -> bool:
        """Whether the player is loading a track (media access must pause)."""
        return self.play_state == PlayState.LOADING

    @property
    def has_rekordbox_track(self) -> bool:
        """Whether the loaded track can be looked up in an ``export.pdb``."""
        return (
            self.track_type == TrackType.REKORDBOX
            and self.track_slot in MEDIA_SLOTS
            and self.rekordbox_id != 0
            and self.track_source_player != 0
        )

    def medium_mounted(self, slot: int) -> bool | None:
        """Whether the player's own ``slot`` holds a mounted medium.

        ``None`` for a slot that is not a medium slot and for states that are
        neither mounted nor empty (a medium being mounted or ejected).
        """
        if slot == TrackSlot.USB:
            raw = self.usb_state
        elif slot == TrackSlot.SD:
            raw = self.sd_state
        else:
            return None
        if raw == MediumState.MOUNTED:
            return True
        if raw == MediumState.EMPTY:
            return False
        return None

    @property
    def effective_bpm(self) -> float | None:
        """Tempo as heard, i.e. track BPM multiplied by the pitch factor."""
        if self.bpm is None:
            return None
        return self.bpm * self.pitch


@dataclass(frozen=True, slots=True)
class MixerStatus:
    """A link-capable mixer reporting its status."""

    device_number: int


Packet = KeepAlive | PlayerStatus | MixerStatus


def parse_packet(port: int, data: bytes) -> Packet | None:
    """Parse a datagram received on ``port``; return ``None`` if not understood."""
    packet_type = _packet_type(data)
    if packet_type is None:
        return None
    if port == KEEP_ALIVE_PORT and packet_type == PacketType.KEEP_ALIVE:
        return parse_keep_alive(data)
    if port == STATUS_PORT and packet_type == PacketType.PLAYER_STATUS:
        return parse_player_status(data)
    if port == STATUS_PORT and packet_type == PacketType.MIXER_STATUS:
        return parse_mixer_status(data)
    return None


def parse_keep_alive(data: bytes) -> KeepAlive | None:
    """Parse a keep-alive packet."""
    if _packet_type(data) != PacketType.KEEP_ALIVE or len(data) < _KA_MIN_LENGTH:
        return None
    device_number = data[_KA_DEVICE_NUMBER]
    if device_number == 0:
        return None
    name = data[_KA_NAME].split(b"\x00", 1)[0].decode("ascii", errors="replace")
    mac = ":".join(f"{byte:02x}" for byte in data[_KA_MAC])
    ip = ipaddress.IPv4Address(bytes(data[_KA_IP]))
    return KeepAlive(device_number=device_number, name=name, mac=mac, ip=ip)


def parse_player_status(data: bytes) -> PlayerStatus | None:
    """Parse a player status packet."""
    if _packet_type(data) != PacketType.PLAYER_STATUS or len(data) < _PS_MIN_LENGTH:
        return None
    device_number = data[_PS_DEVICE_NUMBER]
    if device_number == 0:
        return None

    flags = data[_PS_FLAGS]
    (rekordbox_id,) = struct.unpack_from(">I", data, _PS_REKORDBOX_ID)
    (pitch_raw,) = struct.unpack_from(">I", data, _PS_PITCH)
    (bpm_raw,) = struct.unpack_from(">H", data, _PS_BPM)

    beat_number: int | None = None
    if len(data) >= _PS_BEAT_NUMBER + 4:
        (beat_raw,) = struct.unpack_from(">I", data, _PS_BEAT_NUMBER)
        if beat_raw != _BEAT_NUMBER_UNKNOWN:
            beat_number = beat_raw

    return PlayerStatus(
        device_number=device_number,
        track_source_player=data[_PS_SOURCE_PLAYER],
        track_slot=data[_PS_SLOT],
        track_type=data[_PS_TRACK_TYPE],
        rekordbox_id=rekordbox_id,
        play_state=data[_PS_PLAY_STATE],
        on_air=bool(flags & _FLAG_ON_AIR),
        tempo_master=bool(flags & _FLAG_TEMPO_MASTER),
        play_flag=bool(flags & _FLAG_PLAY),
        pitch=pitch_raw / _PITCH_NEUTRAL,
        bpm=None if bpm_raw == _BPM_UNKNOWN else bpm_raw / 100,
        beat_number=beat_number,
        packet_length=len(data),
        usb_state=data[_PS_USB_STATE],
        sd_state=data[_PS_SD_STATE],
    )


def parse_mixer_status(data: bytes) -> MixerStatus | None:
    """Parse a mixer status packet; only the device number is used."""
    if _packet_type(data) != PacketType.MIXER_STATUS or len(data) < _MS_MIN_LENGTH:
        return None
    device_number = data[_MS_DEVICE_NUMBER]
    if device_number == 0:
        return None
    return MixerStatus(device_number=device_number)


def _packet_type(data: bytes) -> int | None:
    """Return the packet type byte, or ``None`` if this is not a Pro DJ Link packet."""
    if len(data) <= _TYPE_OFFSET or len(data) > MAX_DATAGRAM_SIZE:
        return None
    if not data.startswith(MAGIC):
        return None
    return data[_TYPE_OFFSET]


# --- Packets the device sends ------------------------------------------------------------
#
# A device joins the network by broadcasting a short sequence to port 50000:
# three hello packets, then three packets of each of the three claim stages for
# the device number it wants, and from then on a keep-alive about every 1.5 s.
# Players only send their status packets to devices that have joined this way.
#
# All five packets share a header: the magic, the type byte at 0x0A, a zero
# byte, the device name (20 bytes, zero padded) at 0x0C, then 0x01 at 0x20, a
# kind byte at 0x21 and the total packet length (two bytes) at 0x22. The other
# constant bytes below are the values players are known to accept; where their
# meaning is documented it is named.

VIRTUAL_DEVICE_NUMBERS: Final = range(7, 16)
"""The only device numbers the device ever announces itself with (invariant 2).

Above every player number (1-6), below the numbers of rekordbox computers and
of mixers (33 and up).
"""

DEVICE_NAME_LENGTH: Final = 20
CLAIM_REPEATS: Final = 3
"""Each stage of the join sequence is sent this many times, with a counter 1-3."""


class AnnouncePacketType(enum.IntEnum):
    """Type byte at 0x0A of the packets the device sends to port 50000."""

    CLAIM_STAGE_1 = 0x00
    CLAIM_STAGE_2 = 0x02
    CLAIM_STAGE_3 = 0x04
    KEEP_ALIVE = 0x06
    HELLO = 0x0A


_HEADER_FIXED: Final = 0x20
_HEADER_KIND: Final = 0x21
_HEADER_LENGTH: Final = 0x22

_HELLO_LENGTH: Final = 0x26
_CLAIM_1_LENGTH: Final = 0x2C
_CLAIM_2_LENGTH: Final = 0x32
_CLAIM_3_LENGTH: Final = 0x26
_KEEP_ALIVE_LENGTH: Final = 0x36

ANNOUNCE_PACKET_LENGTHS: Final = frozenset(
    {_HELLO_LENGTH, _CLAIM_1_LENGTH, _CLAIM_2_LENGTH, _CLAIM_3_LENGTH, _KEEP_ALIVE_LENGTH}
)
"""Payload lengths of every packet the device can send (the firewall admits only these)."""

_KIND_KEEP_ALIVE: Final = 0x02
_KIND_CLAIM: Final = 0x03
_KIND_HELLO: Final = 0x04

_CLAIM_AUTO_ASSIGNED: Final = 0x01
"""Byte 0x31 of claim stage 2: the device picked the number itself."""


def _announce_frame(
    packet_type: AnnouncePacketType, kind: int, length: int, name: str
) -> bytearray:
    data = bytearray(length)
    data[0:10] = MAGIC
    data[_TYPE_OFFSET] = packet_type
    data[_KA_NAME] = _encode_name(name)
    data[_HEADER_FIXED] = 0x01
    data[_HEADER_KIND] = kind
    struct.pack_into(">H", data, _HEADER_LENGTH, length)
    return data


def _encode_name(name: str) -> bytes:
    encoded = name.encode("ascii")
    if not encoded or len(encoded) > DEVICE_NAME_LENGTH or b"\x00" in encoded:
        raise ValueError(f"device name must be 1 to {DEVICE_NAME_LENGTH} ASCII characters")
    return encoded.ljust(DEVICE_NAME_LENGTH, b"\x00")


def _check_identity(device_number: int, mac: bytes) -> None:
    if device_number not in VIRTUAL_DEVICE_NUMBERS:
        raise ValueError(
            f"device number {device_number} is outside the virtual range "
            f"{VIRTUAL_DEVICE_NUMBERS.start}-{VIRTUAL_DEVICE_NUMBERS.stop - 1}"
        )
    if len(mac) != 6:
        raise ValueError("a MAC address has 6 bytes")


def build_keep_alive(device_number: int, name: str, mac: bytes, ip: ipaddress.IPv4Address) -> bytes:
    """Return the keep-alive the device broadcasts every 1.5 s once it holds a number.

    Raises :class:`ValueError` for a number outside :data:`VIRTUAL_DEVICE_NUMBERS`.
    """
    _check_identity(device_number, mac)
    data = _announce_frame(
        AnnouncePacketType.KEEP_ALIVE, _KIND_KEEP_ALIVE, _KEEP_ALIVE_LENGTH, name
    )
    data[_KA_DEVICE_NUMBER] = device_number
    data[0x25] = 0x01
    data[_KA_MAC] = mac
    data[_KA_IP] = ip.packed
    data[0x30] = 0x02
    data[0x34] = 0x01
    data[0x35] = 0x64  # the layout newer players (CDJ-3000) accept
    return bytes(data)


def build_join_sequence(
    device_number: int, name: str, mac: bytes, ip: ipaddress.IPv4Address
) -> tuple[bytes, ...]:
    """Return the twelve packets that claim ``device_number``, in sending order.

    Three hello packets, then three packets each of claim stages 1 (MAC), 2 (IP,
    MAC and number) and 3 (number), each stage counting 1 to 3. The caller
    spaces them out (300 ms apart). Raises :class:`ValueError` for a number
    outside :data:`VIRTUAL_DEVICE_NUMBERS`.
    """
    _check_identity(device_number, mac)
    packets: list[bytes] = []
    for _ in range(CLAIM_REPEATS):
        hello = _announce_frame(AnnouncePacketType.HELLO, _KIND_HELLO, _HELLO_LENGTH, name)
        hello[0x24] = 0x01
        hello[0x25] = 0x40
        packets.append(bytes(hello))
    for counter in range(1, CLAIM_REPEATS + 1):
        stage = _announce_frame(
            AnnouncePacketType.CLAIM_STAGE_1, _KIND_CLAIM, _CLAIM_1_LENGTH, name
        )
        stage[0x24] = counter
        stage[0x25] = 0x01
        stage[0x26:0x2C] = mac
        packets.append(bytes(stage))
    for counter in range(1, CLAIM_REPEATS + 1):
        stage = _announce_frame(
            AnnouncePacketType.CLAIM_STAGE_2, _KIND_CLAIM, _CLAIM_2_LENGTH, name
        )
        stage[0x24:0x28] = ip.packed
        stage[0x28:0x2E] = mac
        stage[0x2E] = device_number
        stage[0x2F] = counter
        stage[0x30] = 0x01
        stage[0x31] = _CLAIM_AUTO_ASSIGNED
        packets.append(bytes(stage))
    for counter in range(1, CLAIM_REPEATS + 1):
        stage = _announce_frame(
            AnnouncePacketType.CLAIM_STAGE_3, _KIND_CLAIM, _CLAIM_3_LENGTH, name
        )
        stage[0x24] = device_number
        stage[0x25] = counter
        packets.append(bytes(stage))
    return tuple(packets)
