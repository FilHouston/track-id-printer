# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Typed settings with defaults, validation and (de)serialisation.

The groups and defaults mirror docs/settings.md. All validation lives in
:func:`validate_settings`; :func:`decode_settings` only checks structure and
types (with the field path in every message) and then calls it.

Fields flagged as secrets (``metadata={"secret": True}``) are written to the
settings file but never exported.
"""

from __future__ import annotations

import enum
import math
import re
import secrets
import types
import typing
from dataclasses import MISSING, dataclass, field, fields, is_dataclass, replace
from datetime import datetime
from functools import cache
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from track_id_printer.printer.bluetooth_printer import (
    DEFAULT_CHANNEL,
    RFCOMM_CHANNEL_MAX,
    RFCOMM_CHANNEL_MIN,
    is_bluetooth_address,
)
from track_id_printer.settings.passwords import (
    AP_PASSWORD_ALPHABET,
    MAX_AP_PASSWORD_LENGTH,
    MIN_AP_PASSWORD_LENGTH,
    generate_access_point_password,
    is_valid_password_hash,
)
from track_id_printer.ticket.layout import (
    LABEL_LANGUAGES,
    PAPER_58MM_DOTS,
    PAPER_80MM_DOTS,
    LogoMode,
    QrMode,
    QrSize,
    TrackField,
)

SCHEMA_VERSION: Final = 2
"""Version of the settings document; bump it together with a migration."""

DEFAULT_PROFILE_NAME: Final = "Default"
DEFAULT_AP_NAME: Final = "track-id-printer-XXXX"
"""``XXXX`` is replaced by a random suffix at first start."""
AP_NAME_PLACEHOLDER: Final = "XXXX"
DEFAULT_HOST_NAME: Final = "track-id-printer"
BUNDLED_FONTS: Final = ("default",)
PAPER_WIDTHS_MM: Final = (58, 80)
SERIAL_SPEEDS: Final = (9600, 19200, 38400, 115200)

LOGO_SUFFIXES: Final = (".png", ".jpg", ".jpeg")
LOGO_IMAGE_FORMATS: Final = ("PNG", "JPEG")
"""Pillow formats accepted for logos; other formats are never decoded."""
FONT_SUFFIXES: Final = (".ttf", ".otf")
_ASSET_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_HOST_NAME: Final = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_COUNTRY: Final = re.compile(r"[A-Z]{2}")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PLACEHOLDER: Final = re.compile(r"\{([^{}]*)\}")
_URL_PLACEHOLDERS: Final = frozenset({"artist", "title", "album", "label"})
_AP_NAME_CHARS: Final = re.compile(r"[A-Za-z0-9._-]+")

MAX_PROFILES: Final = 20
MAX_WIFI_NETWORKS: Final = 16
_MAX_MULTILINE: Final = 500
_MAX_MULTILINE_LINES: Final = 10
_MAX_URL: Final = 500
_SAMPLE_TIME: Final = datetime(2026, 1, 2, 3, 4, 5)


class PrinterTransport(enum.Enum):
    """How the receipts reach the printer."""

    BLUETOOTH = "bluetooth"
    """Bluetooth Classic, serial port profile over RFCOMM (the reference build)."""
    SERIAL = "serial"
    """A serial port: the Pi's UART or a USB serial adapter (needs a matching image setup)."""


class BreathingSpeed(enum.Enum):
    """Speed of the LED ring breathing."""

    SLOW = "slow"
    NORMAL = "normal"
    FAST = "fast"


@dataclass(frozen=True, slots=True)
class ReceiptProfile:
    """One named receipt layout."""

    name: str = DEFAULT_PROFILE_NAME
    logo_file: str | None = None
    """File name of the logo in the assets directory."""
    logo_mode: LogoMode = LogoMode.THRESHOLD
    logo_threshold: int = 128
    logo_width_percent: int = 60
    logo_invert: bool = False
    header_text: str = ""
    footer_text: str = ""
    event_name: str = ""
    track_fields: frozenset[TrackField] = field(default_factory=frozenset)
    """Optional fields besides title and artist, which are always printed."""
    master_mark: bool = True
    font: str = "default"
    """Bundled font."""
    font_file: str | None = None
    """File name of an uploaded font in the assets directory; overrides ``font``."""
    title_size: int = 28
    artist_size: int = 22
    text_size: int = 18
    date_format: str = "%Y-%m-%d"
    clock_24h: bool = True
    language: str = "en"
    qr_mode: QrMode = QrMode.OFF
    qr_url: str = ""
    qr_size: QrSize = QrSize.MEDIUM
    qr_show_url: bool = True


@dataclass(frozen=True, slots=True)
class ReceiptSettings:
    """All receipt profiles and the active one."""

    profiles: tuple[ReceiptProfile, ...] = (ReceiptProfile(),)
    active_profile: str = DEFAULT_PROFILE_NAME

    @property
    def active(self) -> ReceiptProfile:
        """The active profile; raises :class:`KeyError` if the name is unknown."""
        for profile in self.profiles:
            if profile.name == self.active_profile:
                return profile
        raise KeyError(self.active_profile)


@dataclass(frozen=True, slots=True)
class BehaviourSettings:
    """Button, selection and LED ring behaviour."""

    cooldown_s: int = 10
    max_tracks: int = 2
    mid_track_min_percent: int = 10
    mid_track_max_percent: int = 90
    rate_limit_per_minute: int = 4
    led_brightness_percent: int = 80
    led_breathing: BreathingSpeed = BreathingSpeed.NORMAL


@dataclass(frozen=True, slots=True)
class TracklistSettings:
    """Tracklist receipt on a double press."""

    enabled: bool = False
    length: int = 10


@dataclass(frozen=True, slots=True)
class PrinterSettings:
    """Receipt printer."""

    transport: PrinterTransport = PrinterTransport.BLUETOOTH
    bluetooth_address: str = ""
    """``AA:BB:CC:DD:EE:FF`` in upper case; empty until a printer is chosen."""
    bluetooth_channel: int = DEFAULT_CHANNEL
    """RFCOMM channel of the printer's serial port profile."""
    paper_width_mm: int = 58
    heating_time: int | None = None
    heating_dots: int | None = None
    """Both heating values ``None`` means the printer default."""
    serial_speed_baud: int = 9600
    """Only used with the serial transport."""
    feed_lines: int = 4
    cutter: bool = False
    paper_out_indication: bool = True

    @property
    def paper_width_dots(self) -> int:
        """Printable width in dots."""
        return PAPER_80MM_DOTS if self.paper_width_mm == 80 else PAPER_58MM_DOTS


@dataclass(frozen=True, slots=True)
class WifiNetwork:
    """A known Wi-Fi network."""

    ssid: str
    password: str = field(default="", metadata={"secret": True})
    """Stored as given, the network manager needs it; empty for an open network."""
    priority: int = 0
    """Higher wins when several known networks are in range."""


@dataclass(frozen=True, slots=True)
class NetworkSettings:
    """Wi-Fi client, access point and host name."""

    wifi: tuple[WifiNetwork, ...] = ()
    wifi_country: str | None = None
    """Regulatory domain; ``None`` until set on first use."""
    ap_name: str = DEFAULT_AP_NAME
    ap_password: str = field(default="", metadata={"secret": True})
    """Plain text because it is printed; empty until generated at first start."""
    ap_window_min: int = 15
    host_name: str = DEFAULT_HOST_NAME


@dataclass(frozen=True, slots=True)
class SystemSettings:
    """Admin access and clock."""

    admin_password_hash: str | None = field(default=None, metadata={"secret": True})
    """Salted scrypt hash; ``None`` until set on first use."""
    time_zone: str = "UTC"


@dataclass(frozen=True, slots=True)
class Settings:
    """Complete device settings."""

    receipt: ReceiptSettings = field(default_factory=ReceiptSettings)
    behaviour: BehaviourSettings = field(default_factory=BehaviourSettings)
    tracklist: TracklistSettings = field(default_factory=TracklistSettings)
    printer: PrinterSettings = field(default_factory=PrinterSettings)
    network: NetworkSettings = field(default_factory=NetworkSettings)
    system: SystemSettings = field(default_factory=SystemSettings)

    def missing_first_use(self) -> tuple[str, ...]:
        """Paths of the settings that must be set on first use."""
        missing = []
        if self.network.wifi_country is None:
            missing.append("network.wifi_country")
        if self.system.admin_password_hash is None:
            missing.append("system.admin_password_hash")
        return tuple(missing)


@dataclass(frozen=True, slots=True)
class SettingsIssue:
    """One problem, with the path of the offending field."""

    path: str
    message: str

    def __str__(self) -> str:
        """Format as ``path: message``."""
        return f"{self.path}: {self.message}"


class SettingsValidationError(ValueError):
    """Settings are invalid; ``issues`` lists every problem found."""

    def __init__(self, issues: typing.Sequence[SettingsIssue]) -> None:
        """Create the error from at least one issue."""
        self.issues = tuple(issues)
        super().__init__("; ".join(str(issue) for issue in self.issues))


def provision_first_start(settings: Settings) -> Settings:
    """Fill in what is generated at first start: access point password and name suffix."""
    network = settings.network
    if not network.ap_password:
        network = replace(network, ap_password=generate_access_point_password())
    if network.ap_name.endswith(AP_NAME_PLACEHOLDER):
        suffix = "".join(secrets.choice("23456789abcdefghjkmnpqrstuvwxyz") for _ in range(4))
        network = replace(network, ap_name=network.ap_name[: -len(AP_NAME_PLACEHOLDER)] + suffix)
    return replace(settings, network=network)


def asset_name_problem(name: str, suffixes: tuple[str, ...]) -> str | None:
    """Return why a file name is not acceptable as an asset, or ``None``."""
    if not _ASSET_NAME.fullmatch(name):
        return "must be a plain file name of letters, digits, '.', '_' and '-' (at most 64)"
    if not name.lower().endswith(suffixes):
        return f"must end with one of {', '.join(suffixes)}"
    return None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class _Checker:
    """Collects issues with the helpers all groups share."""

    def __init__(self) -> None:
        self.issues: list[SettingsIssue] = []

    def add(self, path: str, message: str) -> None:
        self.issues.append(SettingsIssue(path, message))

    def int_range(self, path: str, value: int | None, low: int, high: int) -> None:
        if value is None or not low <= value <= high:
            self.add(path, f"must be between {low} and {high}, got {value}")

    def choice(self, path: str, value: object, allowed: tuple[object, ...]) -> None:
        if value not in allowed:
            names = ", ".join(str(item) for item in allowed)
            self.add(path, f"must be one of {names}, got {value!r}")

    def text(self, path: str, value: str, *, max_len: int, lines: int = 1) -> None:
        if len(value) > max_len:
            self.add(path, f"must be at most {max_len} characters, got {len(value)}")
        if _CONTROL.search(value):
            self.add(path, "must not contain control characters")
        if value.count("\n") + 1 > lines:
            self.add(path, f"must have at most {lines} line(s)")

    def asset(self, path: str, value: str | None, suffixes: tuple[str, ...]) -> None:
        if value is not None:
            problem = asset_name_problem(value, suffixes)
            if problem:
                self.add(path, f"{problem}, got {value!r}")


def _check_profile(check: _Checker, path: str, p: ReceiptProfile) -> None:
    if not p.name or p.name != p.name.strip():
        check.add(f"{path}.name", "must not be empty or start or end with spaces")
    check.text(f"{path}.name", p.name, max_len=40)
    check.asset(f"{path}.logo_file", p.logo_file, LOGO_SUFFIXES)
    check.asset(f"{path}.font_file", p.font_file, FONT_SUFFIXES)
    check.int_range(f"{path}.logo_threshold", p.logo_threshold, 0, 255)
    check.int_range(f"{path}.logo_width_percent", p.logo_width_percent, 1, 100)
    for name in ("header_text", "footer_text"):
        check.text(
            f"{path}.{name}",
            getattr(p, name),
            max_len=_MAX_MULTILINE,
            lines=_MAX_MULTILINE_LINES,
        )
    check.text(f"{path}.event_name", p.event_name, max_len=100)
    check.choice(f"{path}.font", p.font, BUNDLED_FONTS)
    for name in ("title_size", "artist_size", "text_size"):
        check.int_range(f"{path}.{name}", getattr(p, name), 6, 64)
    check.choice(f"{path}.language", p.language, LABEL_LANGUAGES)
    try:
        formatted = _SAMPLE_TIME.strftime(p.date_format)
    except ValueError:
        formatted = ""
    if not p.date_format or len(p.date_format) > 40 or not formatted:
        check.add(f"{path}.date_format", f"must be a valid strftime format, got {p.date_format!r}")
    check.text(f"{path}.date_format", p.date_format, max_len=40)
    if p.qr_mode is not QrMode.OFF:
        check.text(f"{path}.qr_url", p.qr_url, max_len=_MAX_URL)
        if not p.qr_url.startswith(("http://", "https://")) or " " in p.qr_url:
            check.add(f"{path}.qr_url", "must be an http or https URL without spaces")
    if p.qr_mode is QrMode.TEMPLATE:
        unknown = sorted(set(_PLACEHOLDER.findall(p.qr_url)) - _URL_PLACEHOLDERS)
        if unknown:
            allowed = ", ".join(sorted(_URL_PLACEHOLDERS))
            check.add(f"{path}.qr_url", f"unknown placeholder {unknown[0]!r}, use {allowed}")


def _check_receipt(check: _Checker, r: ReceiptSettings) -> None:
    if not 1 <= len(r.profiles) <= MAX_PROFILES:
        check.add("receipt.profiles", f"must contain 1 to {MAX_PROFILES} profiles")
    seen: set[str] = set()
    for index, profile in enumerate(r.profiles):
        _check_profile(check, f"receipt.profiles[{index}]", profile)
        if profile.name in seen:
            check.add(f"receipt.profiles[{index}].name", f"duplicate profile name {profile.name!r}")
        seen.add(profile.name)
    if r.active_profile not in seen:
        check.add("receipt.active_profile", f"unknown profile {r.active_profile!r}")


def _check_behaviour(check: _Checker, b: BehaviourSettings) -> None:
    check.int_range("behaviour.cooldown_s", b.cooldown_s, 0, 120)
    check.int_range("behaviour.max_tracks", b.max_tracks, 1, 2)
    check.int_range("behaviour.mid_track_min_percent", b.mid_track_min_percent, 0, 100)
    check.int_range("behaviour.mid_track_max_percent", b.mid_track_max_percent, 0, 100)
    if b.mid_track_min_percent >= b.mid_track_max_percent:
        check.add(
            "behaviour.mid_track_min_percent",
            f"must be less than mid_track_max_percent ({b.mid_track_max_percent})",
        )
    check.int_range("behaviour.rate_limit_per_minute", b.rate_limit_per_minute, 1, 60)
    check.int_range("behaviour.led_brightness_percent", b.led_brightness_percent, 10, 100)


def _check_printer(check: _Checker, p: PrinterSettings) -> None:
    if p.bluetooth_address and not is_bluetooth_address(p.bluetooth_address):
        check.add(
            "printer.bluetooth_address",
            f"must be empty or six pairs of hex digits like AA:BB:CC:DD:EE:FF, "
            f"got {p.bluetooth_address!r}",
        )
    check.int_range(
        "printer.bluetooth_channel", p.bluetooth_channel, RFCOMM_CHANNEL_MIN, RFCOMM_CHANNEL_MAX
    )
    check.choice("printer.paper_width_mm", p.paper_width_mm, PAPER_WIDTHS_MM)
    check.choice("printer.serial_speed_baud", p.serial_speed_baud, SERIAL_SPEEDS)
    check.int_range("printer.feed_lines", p.feed_lines, 0, 10)
    if (p.heating_time is None) != (p.heating_dots is None):
        check.add("printer.heating_time", "heating_time and heating_dots must be set together")
    if p.heating_time is not None:
        check.int_range("printer.heating_time", p.heating_time, 3, 255)
    if p.heating_dots is not None:
        check.int_range("printer.heating_dots", p.heating_dots, 1, 255)


def _check_network(check: _Checker, n: NetworkSettings) -> None:
    if len(n.wifi) > MAX_WIFI_NETWORKS:
        check.add("network.wifi", f"must contain at most {MAX_WIFI_NETWORKS} networks")
    seen: set[str] = set()
    for index, net in enumerate(n.wifi):
        path = f"network.wifi[{index}]"
        if not 1 <= len(net.ssid.encode("utf-8")) <= 32 or _CONTROL.search(net.ssid):
            check.add(f"{path}.ssid", "must be 1 to 32 bytes without control characters")
        elif net.ssid in seen:
            check.add(f"{path}.ssid", f"duplicate SSID {net.ssid!r}")
        seen.add(net.ssid)
        if net.password and not 8 <= len(net.password) <= 63:
            check.add(f"{path}.password", "must be empty (open network) or 8 to 63 characters")
        check.int_range(f"{path}.priority", net.priority, 0, 100)
    if n.wifi_country is not None and not _COUNTRY.fullmatch(n.wifi_country):
        check.add(
            "network.wifi_country", f"must be a two-letter country code, got {n.wifi_country!r}"
        )
    if not 1 <= len(n.ap_name) <= 32 or not _AP_NAME_CHARS.fullmatch(n.ap_name):
        check.add("network.ap_name", "must be 1 to 32 letters, digits, '.', '_' or '-'")
    if n.ap_password and not (
        MIN_AP_PASSWORD_LENGTH <= len(n.ap_password) <= MAX_AP_PASSWORD_LENGTH
        and all(" " <= c <= "~" for c in n.ap_password)
    ):
        check.add(
            "network.ap_password",
            f"must be {MIN_AP_PASSWORD_LENGTH} to {MAX_AP_PASSWORD_LENGTH} printable ASCII "
            "characters",
        )
    check.int_range("network.ap_window_min", n.ap_window_min, 5, 60)
    if not _HOST_NAME.fullmatch(n.host_name):
        check.add(
            "network.host_name",
            f"must be a lower-case host name label (a-z, 0-9, '-'), got {n.host_name!r}",
        )


def _check_system(check: _Checker, s: SystemSettings) -> None:
    if s.admin_password_hash is not None and not is_valid_password_hash(s.admin_password_hash):
        check.add("system.admin_password_hash", "is not a valid password hash")
    if s.time_zone != "UTC":
        try:
            ZoneInfo(s.time_zone)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            check.add("system.time_zone", f"unknown IANA time zone {s.time_zone!r}")


def validate_settings(settings: Settings) -> tuple[SettingsIssue, ...]:
    """Return every problem of typed settings; an empty tuple means valid."""
    check = _Checker()
    _check_receipt(check, settings.receipt)
    _check_behaviour(check, settings.behaviour)
    check.int_range("tracklist.length", settings.tracklist.length, 3, 20)
    _check_printer(check, settings.printer)
    _check_network(check, settings.network)
    _check_system(check, settings.system)
    return tuple(check.issues)


def ensure_valid(settings: Settings) -> None:
    """Raise :class:`SettingsValidationError` if the settings are invalid."""
    issues = validate_settings(settings)
    if issues:
        raise SettingsValidationError(issues)


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def _encode(value: object, include_secrets: bool) -> Any:
    """Turn settings objects into JSON-compatible values."""
    if is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _encode(getattr(value, f.name), include_secrets)
            for f in fields(value)
            if include_secrets or not f.metadata.get("secret")
        }
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, frozenset):
        # Enum members in definition order, so the output is stable.
        members: list[Any] = list(value)
        order: list[Any] = list(type(members[0]).__members__.values()) if members else []
        return [_encode(item, include_secrets) for item in sorted(members, key=order.index)]
    if isinstance(value, tuple):
        return [_encode(item, include_secrets) for item in value]
    return value


def settings_to_dict(settings: Settings, *, include_secrets: bool) -> dict[str, Any]:
    """Convert settings to a JSON-compatible dict, optionally without passwords."""
    encoded: dict[str, Any] = _encode(settings, include_secrets)
    return encoded


_INVALID: Final = object()


@cache
def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def _type_name(tp: Any) -> str:
    if tp is bool:
        return "true or false"
    if tp is int:
        return "an integer"
    if tp is float:
        return "a number"
    if tp is str:
        return "a string"
    return "an object" if is_dataclass(tp) else "a list"


class _Decoder:
    """Builds typed settings from parsed JSON, collecting issues with field paths."""

    def __init__(self, *, ignore_secrets: bool) -> None:
        self.issues: list[SettingsIssue] = []
        self.warnings: list[str] = []
        self.ignore_secrets = ignore_secrets

    def fail(self, path: str, message: str) -> object:
        self.issues.append(SettingsIssue(path, message))
        return _INVALID

    def decode(self, tp: Any, value: object, path: str) -> object:
        origin = typing.get_origin(tp)
        if origin in (typing.Union, types.UnionType):
            inner = next(arg for arg in typing.get_args(tp) if arg is not type(None))
            return None if value is None else self.decode(inner, value, path)
        if origin is tuple:
            return self._sequence(typing.get_args(tp)[0], value, path, tuple)
        if origin is frozenset:
            return self._sequence(typing.get_args(tp)[0], value, path, frozenset)
        if isinstance(tp, type) and issubclass(tp, enum.Enum):
            try:
                return tp(value)
            except ValueError:
                allowed = ", ".join(repr(member.value) for member in tp)
                return self.fail(path, f"must be one of {allowed}, got {value!r}")
        if is_dataclass(tp):
            return self._dataclass(tp, value, path)
        if tp is bool:
            ok = isinstance(value, bool)
        elif tp is int:
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif tp is float:
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            if ok and not math.isfinite(float(value)):  # type: ignore[arg-type]
                ok = False
            if ok:
                return float(value)  # type: ignore[arg-type]
        else:
            ok = isinstance(value, str)
        if not ok:
            return self.fail(path, f"must be {_type_name(tp)}, got {value!r}")
        return value

    def _sequence(self, item_type: Any, value: object, path: str, kind: type) -> object:
        if not isinstance(value, list):
            return self.fail(path, f"must be a list, got {value!r}")
        items = [self.decode(item_type, item, f"{path}[{i}]") for i, item in enumerate(value)]
        if any(item is _INVALID for item in items):
            return _INVALID
        return kind(items)

    def _dataclass(self, cls: Any, value: object, path: str) -> object:
        if not isinstance(value, dict):
            return self.fail(path, f"must be an object, got {value!r}")
        hints = _hints(cls)
        known = {f.name: f for f in fields(cls)}
        kwargs: dict[str, object] = {}
        failed = False
        for key in value:
            if key in known and self.ignore_secrets and known[key].metadata.get("secret"):
                self.warnings.append(f"{_join(path, key)} ignored: passwords are not imported")
            elif key not in known:
                self.fail(_join(path, str(key)), "unknown setting")
        for name, f in known.items():
            sub = _join(path, name)
            if name not in value or (self.ignore_secrets and f.metadata.get("secret")):
                if f.default is not MISSING:
                    kwargs[name] = f.default
                elif f.default_factory is not MISSING:
                    kwargs[name] = f.default_factory()
                else:
                    self.fail(sub, "is required")
                    failed = True
                continue
            result = self.decode(hints[name], value[name], sub)
            if result is _INVALID:
                failed = True
            else:
                kwargs[name] = result
        return _INVALID if failed else cls(**kwargs)


def _join(path: str, name: str) -> str:
    return f"{path}.{name}" if path else name


def decode_settings(
    data: object, *, ignore_secrets: bool = False
) -> tuple[Settings, tuple[str, ...]]:
    """Build validated settings from parsed JSON; missing keys take their defaults.

    With ``ignore_secrets`` password fields in the data are dropped with a warning.
    Raises :class:`SettingsValidationError` listing every problem. Returns the
    settings and warnings.
    """
    decoder = _Decoder(ignore_secrets=ignore_secrets)
    result = decoder.decode(Settings, data, "")
    if decoder.issues or not isinstance(result, Settings):
        raise SettingsValidationError(decoder.issues)
    ensure_valid(result)
    return result, tuple(decoder.warnings)


__all__ = [
    "AP_PASSWORD_ALPHABET",
    "SCHEMA_VERSION",
    "BehaviourSettings",
    "BreathingSpeed",
    "NetworkSettings",
    "PrinterSettings",
    "PrinterTransport",
    "ReceiptProfile",
    "ReceiptSettings",
    "Settings",
    "SettingsIssue",
    "SettingsValidationError",
    "SystemSettings",
    "TracklistSettings",
    "WifiNetwork",
    "decode_settings",
    "ensure_valid",
    "provision_first_start",
    "settings_to_dict",
    "validate_settings",
]
