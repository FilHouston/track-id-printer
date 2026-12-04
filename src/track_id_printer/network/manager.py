# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Execute Wi-Fi actions: NetworkManager adapter and a fake for tests.

:class:`WifiManager` turns the actions of the state machine into effects and
returns the events that result. :class:`NmcliWifiManager` builds ``nmcli``
command lines and runs them through an injectable runner; it only ever names
the Wi-Fi interface and its own access point profile, so the Ethernet
connection (the DJ network) is never touched. ``LedBlink`` and
``PrintCredentials`` are not Wi-Fi effects: the manager ignores them and the
application executes them.

Notes for the image (issue #34):

- Known networks are NetworkManager profiles that the setup interface creates.
  Their autoconnect must be off, so that the state machine alone decides when
  the device connects. They are connected by profile name, which equals the SSID.
- ``nmcli`` has no property for the regulatory domain, so the country is set
  with ``iw reg set`` (the ``iw`` tool must be in the image).
- The password of the access point appears in the argument list of one
  ``nmcli connection add`` call, visible to local users in the process list for
  a moment. The device has no other local users.
"""

from __future__ import annotations

import abc
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

from track_id_printer.network.credentials import ACCESS_POINT_CIDR
from track_id_printer.network.wifi import (
    AccessPointFailed,
    ClientConnected,
    ClientConnectFailed,
    ConnectClient,
    ScanFinished,
    StartAccessPoint,
    StartScan,
    StopWifi,
    WifiAction,
    WifiEvent,
)

ACCESS_POINT_PROFILE: Final = "track-id-printer-ap"
"""Name of the NetworkManager profile of the access point (owned by this module)."""

CONNECT_WAIT_S: Final = 30
"""Seconds ``nmcli`` waits for a connection to come up."""

_COMMAND_TIMEOUT_S: Final = 60.0
_WIFI_INTERFACE: Final = re.compile(r"^wl[a-z0-9]+$")
_COUNTRY: Final = re.compile(r"^([A-Z]{2}|00)$")
"""Two capital letters, or ``00`` (world regulatory domain, used until a country is set)."""


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of one command."""

    returncode: int
    stdout: str = ""


CommandRunner = Callable[[Sequence[str]], CommandResult]
"""Runs a command given as an argument list (never through a shell)."""


def run_command(args: Sequence[str]) -> CommandResult:
    """Run a command without a shell; a missing program or a timeout counts as failure."""
    try:
        completed = subprocess.run(  # noqa: S603  # list arguments, no shell
            list(args),
            capture_output=True,
            text=True,
            timeout=_COMMAND_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return CommandResult(returncode=-1)
    return CommandResult(completed.returncode, completed.stdout)


def unescape_terse(line: str) -> str:
    """Undo the backslash escaping that ``nmcli -t`` applies to a single-field line."""
    return re.sub(r"\\(.)", r"\1", line)


def parse_scan_output(stdout: str) -> tuple[str, ...]:
    """Return the distinct, non-empty SSIDs from ``nmcli -t -f SSID device wifi list``."""
    seen: dict[str, None] = {}
    for line in stdout.splitlines():
        ssid = unescape_terse(line)
        if ssid:
            seen[ssid] = None
    return tuple(seen)


class WifiManager(abc.ABC):
    """Executes Wi-Fi actions and reports the resulting events."""

    @abc.abstractmethod
    def scan(self) -> tuple[str, ...]:
        """Switch the radio on if needed and return the visible SSIDs."""

    @abc.abstractmethod
    def connect_client(self, ssid: str) -> bool:
        """Connect to a known network by its saved profile; return whether it came up."""

    @abc.abstractmethod
    def start_access_point(self, ssid: str, password: str, channel: int) -> bool:
        """Open the WPA2 access point, replacing a client connection; return success."""

    @abc.abstractmethod
    def stop_wifi(self) -> None:
        """Switch the Wi-Fi radio off."""

    @abc.abstractmethod
    def link_is_up(self) -> bool:
        """Whether the Wi-Fi interface is currently connected (to detect a lost client)."""

    def execute(self, action: WifiAction) -> tuple[WifiEvent, ...]:
        """Execute one action and return the events to feed back into the state machine."""
        if isinstance(action, StartScan):
            return (ScanFinished(self.scan()),)
        if isinstance(action, ConnectClient):
            if self.connect_client(action.ssid):
                return (ClientConnected(),)
            return (ClientConnectFailed(),)
        if isinstance(action, StartAccessPoint):
            if self.start_access_point(action.ssid, action.password, action.channel):
                return ()
            return (AccessPointFailed(),)
        if isinstance(action, StopWifi):
            self.stop_wifi()
        return ()


class NmcliWifiManager(WifiManager):
    """Drives NetworkManager through ``nmcli`` (and ``iw`` for the country)."""

    def __init__(  # noqa: D107
        self,
        *,
        interface: str = "wlan0",
        country: str,
        runner: CommandRunner = run_command,
    ) -> None:
        if not _WIFI_INTERFACE.fullmatch(interface):
            raise ValueError(f"not a Wi-Fi interface name: {interface!r}")
        if not _COUNTRY.fullmatch(country):
            raise ValueError(f"country must be two capital letters or 00: {country!r}")
        self._interface = interface
        self._country = country
        self._run = runner

    # --- command builders (pure) -------------------------------------------------------------

    def radio_command(self, *, on: bool) -> list[str]:
        """Command that switches the Wi-Fi radio on or off."""
        return ["nmcli", "radio", "wifi", "on" if on else "off"]

    def country_command(self) -> list[str]:
        """Command that sets the regulatory domain."""
        return ["iw", "reg", "set", self._country]

    def scan_command(self) -> list[str]:
        """Command that rescans and lists the SSIDs in terse form."""
        return [
            "nmcli", "-t", "-f", "SSID", "device", "wifi", "list",
            "ifname", self._interface, "--rescan", "yes",
        ]  # fmt: skip

    def connect_command(self, ssid: str) -> list[str]:
        """Command that activates the saved profile named like the SSID on Wi-Fi."""
        return [
            "nmcli", "--wait", str(CONNECT_WAIT_S), "connection", "up",
            "id", ssid, "ifname", self._interface,
        ]  # fmt: skip

    def delete_access_point_command(self) -> list[str]:
        """Command that removes a leftover access point profile."""
        return ["nmcli", "connection", "delete", "id", ACCESS_POINT_PROFILE]

    def add_access_point_command(self, ssid: str, password: str, channel: int) -> list[str]:
        """Command that creates the access point profile.

        WPA2 only (RSN with CCMP), a fixed address, and ``ipv4.method shared``
        (DHCP and DNS for clients) on the Wi-Fi interface only. The profile
        does not autoconnect.
        """
        if not 1 <= len(ssid.encode()) <= 32:
            raise ValueError("SSID must be 1 to 32 bytes")
        if not 8 <= len(password) <= 63:
            raise ValueError("WPA2 passphrase must be 8 to 63 characters")
        if not 1 <= channel <= 165:
            raise ValueError(f"invalid channel: {channel}")
        band = "bg" if channel <= 14 else "a"
        return [
            "nmcli", "connection", "add",
            "type", "wifi",
            "ifname", self._interface,
            "con-name", ACCESS_POINT_PROFILE,
            "ssid", ssid,
            "connection.autoconnect", "no",
            "802-11-wireless.mode", "ap",
            "802-11-wireless.band", band,
            "802-11-wireless.channel", str(channel),
            "wifi-sec.key-mgmt", "wpa-psk",
            "wifi-sec.proto", "rsn",
            "wifi-sec.pairwise", "ccmp",
            "wifi-sec.group", "ccmp",
            "wifi-sec.psk", password,
            "ipv4.method", "shared",
            "ipv4.addresses", ACCESS_POINT_CIDR,
            "ipv6.method", "disabled",
        ]  # fmt: skip

    def up_access_point_command(self) -> list[str]:
        """Command that activates the access point profile on Wi-Fi."""
        return [
            "nmcli", "--wait", str(CONNECT_WAIT_S), "connection", "up",
            "id", ACCESS_POINT_PROFILE, "ifname", self._interface,
        ]  # fmt: skip

    def link_command(self) -> list[str]:
        """Command that prints the state of the Wi-Fi device (``100 (connected)``)."""
        return ["nmcli", "-t", "-g", "GENERAL.STATE", "device", "show", self._interface]

    # --- WifiManager -------------------------------------------------------------------------

    def _prepare_radio(self) -> bool:
        self._run(self.country_command())  # best effort: iw may refuse on some drivers
        return self._run(self.radio_command(on=True)).returncode == 0

    def scan(self) -> tuple[str, ...]:
        """Switch the radio on and return the visible SSIDs (empty on failure)."""
        if not self._prepare_radio():
            return ()
        result = self._run(self.scan_command())
        if result.returncode != 0:
            return ()
        return parse_scan_output(result.stdout)

    def connect_client(self, ssid: str) -> bool:
        """Activate the saved profile of ``ssid`` on the Wi-Fi interface."""
        if not self._prepare_radio():
            return False
        return self._run(self.connect_command(ssid)).returncode == 0

    def start_access_point(self, ssid: str, password: str, channel: int) -> bool:
        """Create and activate the access point profile; this replaces a client connection."""
        add = self.add_access_point_command(ssid, password, channel)
        if not self._prepare_radio():
            return False
        self._run(self.delete_access_point_command())  # fails harmlessly if none exists
        if self._run(add).returncode != 0:
            return False
        return self._run(self.up_access_point_command()).returncode == 0

    def stop_wifi(self) -> None:
        """Switch the radio off; this also takes down the access point."""
        self._run(self.radio_command(on=False))

    def link_is_up(self) -> bool:
        """Whether the Wi-Fi device reports state 100 (connected)."""
        result = self._run(self.link_command())
        return result.returncode == 0 and result.stdout.strip().startswith("100")


@dataclass(slots=True)
class FakeWifiManager(WifiManager):
    """Records actions and simulates scan results and connection outcomes."""

    visible_ssids: tuple[str, ...] = ()
    connectable: set[str] = field(default_factory=set)
    """SSIDs that connect successfully."""
    access_point_works: bool = True
    link_up: bool = False
    executed: list[WifiAction] = field(default_factory=list)
    """Every action passed to :meth:`execute`, in order."""
    access_point: StartAccessPoint | None = None
    """The access point that is currently open."""
    radio_on: bool = False
    connected_ssid: str | None = None

    def execute(self, action: WifiAction) -> tuple[WifiEvent, ...]:
        """Record the action, then execute it like the real manager."""
        self.executed.append(action)
        return WifiManager.execute(self, action)

    def scan(self) -> tuple[str, ...]:
        """Return the configured visible networks."""
        self.radio_on = True
        return self.visible_ssids

    def connect_client(self, ssid: str) -> bool:
        """Connect if ``ssid`` is in :attr:`connectable`."""
        self.radio_on = True
        ok = ssid in self.connectable
        self.connected_ssid = ssid if ok else None
        self.link_up = ok
        return ok

    def start_access_point(self, ssid: str, password: str, channel: int) -> bool:
        """Open the access point if :attr:`access_point_works`; this drops a client."""
        self.radio_on = True
        self.connected_ssid = None
        self.link_up = False
        if not self.access_point_works:
            return False
        self.access_point = StartAccessPoint(ssid, password, channel)
        return True

    def stop_wifi(self) -> None:
        """Switch everything off."""
        self.radio_on = False
        self.access_point = None
        self.connected_ssid = None
        self.link_up = False

    def link_is_up(self) -> bool:
        """Return :attr:`link_up`."""
        return self.link_up
