# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turn submitted forms into settings; all rules come from ``settings.schema``.

Each ``apply_*`` function reads the fields of one form, builds the new
settings from the current ones and lets :func:`validate_settings` judge the
result. Problems are returned per form field, so the page can show them next
to the input. Parsing only checks what the schema cannot see (is it a number
at all).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Final

from track_id_printer.settings import (
    BreathingSpeed,
    PrinterTransport,
    Settings,
    SettingsIssue,
    WifiNetwork,
    validate_settings,
)

GENERAL: Final = "_general"
"""Key for problems that belong to no single field."""
NEW_ROW: Final = "new"
"""Row key of the "add a network" row in the Wi-Fi form."""
MAX_FIELD_LENGTH: Final = 200

Errors = dict[str, list[str]]


@dataclass(slots=True)
class FormResult:
    """Outcome of a form: new settings if valid, else the problems and the values to show."""

    settings: Settings | None
    errors: Errors = field(default_factory=dict)
    values: dict[str, str] = field(default_factory=dict)
    """Submitted values for re-rendering; never contains passwords."""

    @property
    def ok(self) -> bool:
        """Whether the form is valid."""
        return self.settings is not None and not self.errors


class _Reader:
    """Reads typed values from a submitted form and remembers parse errors."""

    def __init__(self, data: Mapping[str, str], checkboxes: tuple[str, ...] = ()) -> None:
        self.data = data
        self.errors: Errors = {}
        self.values = {k: v[:MAX_FIELD_LENGTH] for k, v in data.items() if "password" not in k}
        for name in checkboxes:
            self.values[name] = "on" if name in data else ""

    def add_error(self, name: str, message: str) -> None:
        self.errors.setdefault(name, []).append(message)

    def integer(self, name: str, fallback: int) -> int:
        raw = self.data.get(name, "").strip()
        try:
            return int(raw)
        except ValueError:
            self.add_error(name, "must be a whole number")
            return fallback

    def optional_integer(self, name: str) -> int | None:
        if not self.data.get(name, "").strip():
            return None
        return self.integer(name, 0)

    def text(self, name: str) -> str:
        return self.data.get(name, "").strip()

    def flag(self, name: str) -> bool:
        return name in self.data


def field_name(path: str) -> str:
    """Return the form field that a settings path (``group.name``) belongs to."""
    group, _, rest = path.partition(".")
    return f"tracklist_{rest}" if group == "tracklist" else rest


def _judge(
    reader: _Reader,
    candidate: Settings,
    known: tuple[str, ...],
    *,
    rename: Mapping[str, str] | None = None,
) -> FormResult:
    """Validate the candidate and attach schema issues to the form fields."""
    # Fields that failed to parse keep the old value; report only the parse error.
    for issue in validate_settings(candidate):
        name = _issue_field(issue, rename)
        if name in known and name not in reader.errors:
            reader.add_error(name, issue.message)
        elif name not in known:
            reader.add_error(GENERAL, str(issue))
    if reader.errors:
        return FormResult(None, reader.errors, reader.values)
    return FormResult(candidate, {}, reader.values)


def _issue_field(issue: SettingsIssue, rename: Mapping[str, str] | None) -> str:
    if rename is not None and issue.path in rename:
        return rename[issue.path]
    return field_name(issue.path)


# ---------------------------------------------------------------------------
# Behaviour
# ---------------------------------------------------------------------------

BEHAVIOUR_FIELDS: Final = (
    "cooldown_s",
    "max_tracks",
    "mid_track_min_percent",
    "mid_track_max_percent",
    "rate_limit_per_minute",
    "led_brightness_percent",
    "led_breathing",
    "tracklist_enabled",
    "tracklist_length",
)


def behaviour_values(settings: Settings) -> dict[str, str]:
    """Form values for the behaviour page."""
    b, t = settings.behaviour, settings.tracklist
    return {
        "cooldown_s": str(b.cooldown_s),
        "max_tracks": str(b.max_tracks),
        "mid_track_min_percent": str(b.mid_track_min_percent),
        "mid_track_max_percent": str(b.mid_track_max_percent),
        "rate_limit_per_minute": str(b.rate_limit_per_minute),
        "led_brightness_percent": str(b.led_brightness_percent),
        "led_breathing": b.led_breathing.value,
        "tracklist_enabled": "on" if t.enabled else "",
        "tracklist_length": str(t.length),
    }


def apply_behaviour(current: Settings, data: Mapping[str, str]) -> FormResult:
    """Read the behaviour form."""
    reader = _Reader(data, ("tracklist_enabled",))
    b, t = current.behaviour, current.tracklist
    try:
        speed = BreathingSpeed(reader.text("led_breathing"))
    except ValueError:
        reader.add_error("led_breathing", "must be slow, normal or fast")
        speed = b.led_breathing
    behaviour = replace(
        b,
        cooldown_s=reader.integer("cooldown_s", b.cooldown_s),
        max_tracks=reader.integer("max_tracks", b.max_tracks),
        mid_track_min_percent=reader.integer("mid_track_min_percent", b.mid_track_min_percent),
        mid_track_max_percent=reader.integer("mid_track_max_percent", b.mid_track_max_percent),
        rate_limit_per_minute=reader.integer("rate_limit_per_minute", b.rate_limit_per_minute),
        led_brightness_percent=reader.integer("led_brightness_percent", b.led_brightness_percent),
        led_breathing=speed,
    )
    tracklist = replace(
        t,
        enabled=reader.flag("tracklist_enabled"),
        length=reader.integer("tracklist_length", t.length),
    )
    candidate = replace(current, behaviour=behaviour, tracklist=tracklist)
    return _judge(reader, candidate, BEHAVIOUR_FIELDS)


# ---------------------------------------------------------------------------
# Printer
# ---------------------------------------------------------------------------

PRINTER_FIELDS: Final = (
    "transport",
    "bluetooth_address",
    "bluetooth_channel",
    "paper_width_mm",
    "heating_time",
    "heating_dots",
    "serial_speed_baud",
    "feed_lines",
    "cutter",
    "paper_out_indication",
)


def printer_values(settings: Settings) -> dict[str, str]:
    """Form values for the printer page."""
    p = settings.printer
    return {
        "transport": p.transport.value,
        "bluetooth_address": p.bluetooth_address,
        "bluetooth_channel": str(p.bluetooth_channel),
        "paper_width_mm": str(p.paper_width_mm),
        "heating_time": "" if p.heating_time is None else str(p.heating_time),
        "heating_dots": "" if p.heating_dots is None else str(p.heating_dots),
        "serial_speed_baud": str(p.serial_speed_baud),
        "feed_lines": str(p.feed_lines),
        "cutter": "on" if p.cutter else "",
        "paper_out_indication": "on" if p.paper_out_indication else "",
    }


def apply_printer(current: Settings, data: Mapping[str, str]) -> FormResult:
    """Read the printer form; empty heating values mean the printer default.

    The Bluetooth address is accepted with ``-`` or ``:`` and in any case and
    stored in the canonical form ``AA:BB:CC:DD:EE:FF``.
    """
    reader = _Reader(data, ("cutter", "paper_out_indication"))
    p = current.printer
    try:
        transport = PrinterTransport(reader.text("transport"))
    except ValueError:
        reader.add_error("transport", "must be bluetooth or serial")
        transport = p.transport
    address = reader.text("bluetooth_address").upper().replace("-", ":")
    reader.values["bluetooth_address"] = address[:MAX_FIELD_LENGTH]
    printer = replace(
        p,
        transport=transport,
        bluetooth_address=address,
        bluetooth_channel=reader.integer("bluetooth_channel", p.bluetooth_channel),
        paper_width_mm=reader.integer("paper_width_mm", p.paper_width_mm),
        heating_time=reader.optional_integer("heating_time"),
        heating_dots=reader.optional_integer("heating_dots"),
        serial_speed_baud=reader.integer("serial_speed_baud", p.serial_speed_baud),
        feed_lines=reader.integer("feed_lines", p.feed_lines),
        cutter=reader.flag("cutter"),
        paper_out_indication=reader.flag("paper_out_indication"),
    )
    return _judge(reader, replace(current, printer=printer), PRINTER_FIELDS)


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

GENERAL_NETWORK_FIELDS: Final = ("wifi_country", "host_name")
ACCESS_POINT_FIELDS: Final = ("ap_name", "ap_password", "ap_window_min")


def network_values(settings: Settings) -> dict[str, str]:
    """Form values for the general and access point forms of the network page."""
    n = settings.network
    return {
        "wifi_country": n.wifi_country or "",
        "host_name": n.host_name,
        "ap_name": n.ap_name,
        "ap_window_min": str(n.ap_window_min),
    }


def apply_network_general(current: Settings, data: Mapping[str, str]) -> FormResult:
    """Read Wi-Fi country and host name."""
    reader = _Reader(data)
    network = replace(
        current.network,
        wifi_country=reader.text("wifi_country").upper(),
        host_name=reader.text("host_name").lower(),
    )
    reader.values["wifi_country"] = network.wifi_country or ""
    return _judge(reader, replace(current, network=network), GENERAL_NETWORK_FIELDS)


def apply_access_point(current: Settings, data: Mapping[str, str]) -> FormResult:
    """Read the access point form; an empty password keeps the current one."""
    reader = _Reader(data)
    n = current.network
    new_password = data.get("ap_password", "")
    network = replace(
        n,
        ap_name=reader.text("ap_name"),
        ap_password=new_password or n.ap_password,
        ap_window_min=reader.integer("ap_window_min", n.ap_window_min),
    )
    return _judge(reader, replace(current, network=network), ACCESS_POINT_FIELDS)


@dataclass(frozen=True, slots=True)
class WifiRow:
    """One row of the Wi-Fi form."""

    key: str
    ssid: str
    priority: str
    remove: bool = False
    known: bool = True
    """Whether the network is already stored (its SSID cannot be edited)."""


def wifi_rows(settings: Settings) -> list[WifiRow]:
    """Rows for the stored networks (highest priority first) and the empty "add" row."""
    rows = [
        WifiRow(str(i), net.ssid, str(net.priority)) for i, net in enumerate(settings.network.wifi)
    ]
    return [*rows, WifiRow(NEW_ROW, "", "50", known=False)]


@dataclass(slots=True)
class WifiResult(FormResult):
    """Result of the Wi-Fi form plus the rows to show again."""

    rows: list[WifiRow] = field(default_factory=list)


def apply_wifi(current: Settings, data: Mapping[str, str]) -> WifiResult:
    """Read the Wi-Fi form: update priorities and passwords, remove rows, add one network.

    Existing rows are identified by their index in the stored list, which the
    form carries in ``wifi_ssid_<index>``; the SSID is checked against the
    stored one so that a stale form cannot change the wrong network.
    """
    reader = _Reader(data)
    stored = current.network.wifi
    rows: list[WifiRow] = []
    networks: list[tuple[str, WifiNetwork]] = []
    for index, net in enumerate(stored):
        key = str(index)
        if data.get(f"wifi_ssid_{key}") != net.ssid:
            reader.add_error(GENERAL, "The list of networks changed; reload the page and try again")
            break
        remove = f"wifi_remove_{key}" in data
        priority = reader.integer(f"wifi_priority_{key}", net.priority)
        rows.append(WifiRow(key, net.ssid, data.get(f"wifi_priority_{key}", ""), remove))
        if not remove:
            password = data.get(f"wifi_password_{key}", "") or net.password
            networks.append((key, replace(net, priority=priority, password=password)))
    ssid = data.get(f"wifi_ssid_{NEW_ROW}", "").strip()
    new_password = data.get(f"wifi_password_{NEW_ROW}", "")
    new_priority = data.get(f"wifi_priority_{NEW_ROW}", "").strip()
    if ssid or new_password:
        priority = reader.integer(f"wifi_priority_{NEW_ROW}", 50) if new_priority else 50
        networks.append((NEW_ROW, WifiNetwork(ssid=ssid, password=new_password, priority=priority)))
    networks.sort(key=lambda item: -item[1].priority)
    keys = [key for key, _ in networks]
    candidate = replace(
        current, network=replace(current.network, wifi=tuple(net for _, net in networks))
    )
    rename: dict[str, str] = {}
    for position, key in enumerate(keys):
        for attribute in ("ssid", "password", "priority"):
            rename[f"network.wifi[{position}].{attribute}"] = f"wifi_{attribute}_{key}"
    known = tuple(rename.values())
    result = _judge(reader, candidate, known, rename=rename)
    rows.append(WifiRow(NEW_ROW, ssid, new_priority or "50", known=False))
    return WifiResult(result.settings, result.errors, result.values, rows)


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------

SYSTEM_FIELDS: Final = ("time_zone",)


def system_values(settings: Settings) -> dict[str, str]:
    """Form values for the system page."""
    return {"time_zone": settings.system.time_zone}


def apply_time_zone(current: Settings, data: Mapping[str, str]) -> FormResult:
    """Read the time zone form."""
    reader = _Reader(data)
    system = replace(current.system, time_zone=reader.text("time_zone"))
    return _judge(reader, replace(current, system=system), SYSTEM_FIELDS)


__all__ = [
    "ACCESS_POINT_FIELDS",
    "GENERAL",
    "GENERAL_NETWORK_FIELDS",
    "NEW_ROW",
    "Errors",
    "FormResult",
    "WifiResult",
    "WifiRow",
    "apply_access_point",
    "apply_behaviour",
    "apply_network_general",
    "apply_printer",
    "apply_time_zone",
    "apply_wifi",
    "behaviour_values",
    "field_name",
    "network_values",
    "printer_values",
    "system_values",
    "wifi_rows",
]
