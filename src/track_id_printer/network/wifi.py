# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Wi-Fi behaviour of ADR 0014 as a pure state machine.

:class:`WifiStateMachine` has no clock, no sockets and no network manager. The
caller passes ``now`` (seconds, any monotonic origin) to every call, feeds
results back as events and executes the returned actions (see
:mod:`track_id_printer.network.manager`).

Behaviour:

- ``start`` (power-up): scan for the known networks for at most
  ``scan_timeout_s`` (repeated scans every ``rescan_interval_s`` until the
  window ends). If one is found, connect (candidates in priority order). If no
  known network is found, or none is configured, or every candidate fails to
  connect, open the access point.
- Access point: open for ``access_point_window_s`` (default 15 minutes). Every
  :meth:`~WifiStateMachine.note_activity` extends the end to at least
  ``now + window``. After the window Wi-Fi is switched off until the next
  power-up (``ACCESS_POINT_EXPIRED``); nothing reopens it except a long press.
- A lost client connection is retried in the background every
  ``retry_interval_s`` without end and never opens the access point.
- Long press (:meth:`~WifiStateMachine.request_access_point`): see below.

Interpretations of points ADR 0014 leaves open:

- The long press works in every state, including ``CLIENT_CONNECTED``. The
  radio is single (ADR constraint), so the access point replaces the client
  connection; the adapter takes the client down when it starts the access
  point. When the window ends Wi-Fi is off; the client connection is not
  restored before the next power-up. This keeps the rule "after the window,
  Wi-Fi is off until power-up" free of exceptions.
- A long press while the access point is already open ends no earlier than
  ``now + window`` and prints the credentials again. The access point is not
  restarted: the receipt shows the name and password it was opened with (the
  *active* ones), also if the settings changed since. Restarting would drop
  the phone that is most likely just being used to change them; the new values
  apply the next time the access point is opened.
- The credentials receipt is requested only by a long press, never when the
  access point opens at power-up (ADR: "printed only when opened on demand").
  It is issued only after the adapter confirmed that the access point is up
  (:class:`AccessPointStarted`); if starting fails there is no receipt.
- A failure to start the access point switches Wi-Fi off (``StopWifi``); it is
  not retried automatically. A new long press tries again.
- Connect attempts that give no result within ``connect_timeout_s`` count as
  failed. While connecting at power-up a failure moves on to the next
  candidate; after a lost connection it schedules the next retry.
- Events that do not fit the current state (for example a late scan result)
  are ignored.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from track_id_printer.network.credentials import ACCESS_POINT_ADDRESS

DEFAULT_ACCESS_POINT_WINDOW_S = 15 * 60.0
"""Default time the access point stays open (docs/settings.md)."""


class WifiState(enum.Enum):
    """States of the Wi-Fi state machine."""

    OFF = "off"
    """Before ``start``: nothing has happened yet."""
    SCANNING = "scanning"
    CLIENT_CONNECTING = "client_connecting"
    CLIENT_CONNECTED = "client_connected"
    ACCESS_POINT = "access_point"
    ACCESS_POINT_EXPIRED = "access_point_expired"
    """The access point window ended; Wi-Fi is off until the next power-up."""


# --- Actions: what the caller has to execute -------------------------------------------------


@dataclass(frozen=True, slots=True)
class StartScan:
    """Scan for visible networks; answer with :class:`ScanFinished`."""


@dataclass(frozen=True, slots=True)
class ConnectClient:
    """Connect to the known network ``ssid``; answer with a connect event."""

    ssid: str


@dataclass(frozen=True, slots=True)
class StartAccessPoint:
    """Open the WPA2 access point (replacing a client connection if there is one)."""

    ssid: str
    password: str
    channel: int


@dataclass(frozen=True, slots=True)
class StopWifi:
    """Switch the Wi-Fi radio off."""


@dataclass(frozen=True, slots=True)
class PrintCredentials:
    """Print the credentials receipt (see ``credentials_receipt_lines``)."""

    ssid: str
    password: str
    address: str


@dataclass(frozen=True, slots=True)
class LedBlink:
    """Start (``on``) or stop the short LED blink that shows an open access point."""

    on: bool


WifiAction = StartScan | ConnectClient | StartAccessPoint | StopWifi | PrintCredentials | LedBlink


# --- Events: what the caller reports ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ScanFinished:
    """A scan ended; ``ssids`` are the visible network names."""

    ssids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClientConnected:
    """The client connection is up."""


@dataclass(frozen=True, slots=True)
class ClientConnectFailed:
    """A connect attempt failed."""


@dataclass(frozen=True, slots=True)
class ClientLost:
    """An established client connection dropped."""


@dataclass(frozen=True, slots=True)
class AccessPointFailed:
    """The access point could not be started."""


@dataclass(frozen=True, slots=True)
class AccessPointStarted:
    """The access point is up with the name and password of :class:`StartAccessPoint`."""


WifiEvent = (
    ScanFinished
    | ClientConnected
    | ClientConnectFailed
    | ClientLost
    | AccessPointFailed
    | AccessPointStarted
)


@dataclass(frozen=True, slots=True)
class WifiConfig:
    """Settings of the state machine."""

    known_ssids: tuple[str, ...]
    """Known networks, highest priority first."""
    access_point_ssid: str
    access_point_password: str
    access_point_channel: int = 6
    access_point_window_s: float = DEFAULT_ACCESS_POINT_WINDOW_S
    access_point_address: str = ACCESS_POINT_ADDRESS
    scan_timeout_s: float = 30.0
    rescan_interval_s: float = 5.0
    connect_timeout_s: float = 30.0
    retry_interval_s: float = 30.0


class WifiStateMachine:
    """Decides what Wi-Fi does; see the module docstring."""

    def __init__(self, config: WifiConfig) -> None:  # noqa: D107
        self._config = config
        self._state = WifiState.OFF
        self._scan_deadline = 0.0
        self._next_scan_at: float | None = None
        self._candidates: tuple[str, ...] = ()
        self._candidate_index = 0
        self._ssid = ""
        self._lost = False
        self._connect_deadline: float | None = None
        self._retry_at: float | None = None
        self._ap_deadline = 0.0
        self._ap_active: StartAccessPoint | None = None
        """What the access point was opened with; unlike ``config`` it ignores later changes."""
        self._ap_confirmed = False
        self._ap_print_pending = False
        """A long press waits for the confirmation before the receipt is printed."""

    @property
    def state(self) -> WifiState:
        """The current state."""
        return self._state

    @property
    def access_point_deadline(self) -> float | None:
        """When the open access point closes, or ``None`` if it is not open."""
        return self._ap_deadline if self._state is WifiState.ACCESS_POINT else None

    @property
    def access_point_ssid(self) -> str | None:
        """The name the open access point was started with, or ``None`` if it is not open."""
        active = self._ap_active
        return active.ssid if active is not None and self._state is WifiState.ACCESS_POINT else None

    def update_config(self, config: WifiConfig) -> None:
        """Use a new configuration for later decisions (settings reload).

        Nothing that already happened is undone: an open access point keeps its
        name, password and deadline until it is opened again, and a connection
        in progress continues; known networks, the window length and the
        access point credentials apply to the next scan, connect or opening.
        """
        self._config = config

    def start(self, now: float) -> list[WifiAction]:
        """Power-up: scan for known networks, or open the access point if there are none."""
        if self._state is not WifiState.OFF:
            return []
        if not self._config.known_ssids:
            return self._open_access_point(now, print_credentials=False)
        self._state = WifiState.SCANNING
        self._scan_deadline = now + self._config.scan_timeout_s
        return [StartScan()]

    def tick(self, now: float) -> list[WifiAction]:
        """Advance timers; call regularly (about once per second is enough)."""
        if self._state is WifiState.SCANNING:
            if now >= self._scan_deadline:
                return self._open_access_point(now, print_credentials=False)
            if self._next_scan_at is not None and now >= self._next_scan_at:
                self._next_scan_at = None
                return [StartScan()]
        elif self._state is WifiState.CLIENT_CONNECTING:
            if self._connect_deadline is not None and now >= self._connect_deadline:
                return self._connect_failed(now)
            if self._retry_at is not None and now >= self._retry_at:
                self._retry_at = None
                self._connect_deadline = now + self._config.connect_timeout_s
                return [ConnectClient(self._ssid)]
        elif self._state is WifiState.ACCESS_POINT and now >= self._ap_deadline:
            self._state = WifiState.ACCESS_POINT_EXPIRED
            self._ap_print_pending = False
            return [LedBlink(on=False), StopWifi()]
        return []

    def on_event(self, event: WifiEvent, now: float) -> list[WifiAction]:
        """Handle the result of an action or a change reported by the network manager."""
        state = self._state
        if state is WifiState.SCANNING and isinstance(event, ScanFinished):
            return self._scan_finished(event, now)
        if state is WifiState.CLIENT_CONNECTING:
            if isinstance(event, ClientConnected):
                self._state = WifiState.CLIENT_CONNECTED
                self._lost = False
                self._connect_deadline = None
                self._retry_at = None
            elif isinstance(event, ClientConnectFailed):
                return self._connect_failed(now)
        elif state is WifiState.CLIENT_CONNECTED and isinstance(event, ClientLost):
            # Background retries; the access point is never opened for this.
            self._state = WifiState.CLIENT_CONNECTING
            self._lost = True
            self._connect_deadline = None
            self._retry_at = now
        elif state is WifiState.ACCESS_POINT and isinstance(event, AccessPointFailed):
            self._state = WifiState.ACCESS_POINT_EXPIRED
            self._ap_print_pending = False
            return [LedBlink(on=False), StopWifi()]
        elif state is WifiState.ACCESS_POINT and isinstance(event, AccessPointStarted):
            self._ap_confirmed = True
            if self._ap_print_pending:
                self._ap_print_pending = False
                return [self._credentials()]
        return []

    def note_activity(self, now: float) -> None:
        """Report web interface use: keep the open access point at least one window longer."""
        if self._state is WifiState.ACCESS_POINT:
            self._ap_deadline = max(self._ap_deadline, now + self._config.access_point_window_s)

    def request_access_point(self, now: float) -> list[WifiAction]:
        """Long press: open the access point for one window and print the credentials."""
        if self._state is WifiState.ACCESS_POINT:
            self._ap_deadline = max(self._ap_deadline, now + self._config.access_point_window_s)
            if not self._ap_confirmed:
                self._ap_print_pending = True  # still starting: print once it is up
                return []
            return [self._credentials()]
        return self._open_access_point(now, print_credentials=True)

    # --- internals ---------------------------------------------------------------------------

    def _credentials(self) -> PrintCredentials:
        active = self._ap_active
        assert active is not None  # noqa: S101  # only asked for while the access point is open
        return PrintCredentials(active.ssid, active.password, self._config.access_point_address)

    def _open_access_point(self, now: float, *, print_credentials: bool) -> list[WifiAction]:
        config = self._config
        self._state = WifiState.ACCESS_POINT
        self._ap_deadline = now + config.access_point_window_s
        self._next_scan_at = None
        self._connect_deadline = None
        self._retry_at = None
        self._lost = False
        active = StartAccessPoint(
            config.access_point_ssid, config.access_point_password, config.access_point_channel
        )
        self._ap_active = active
        self._ap_confirmed = False
        self._ap_print_pending = print_credentials  # printed when the start is confirmed
        return [active, LedBlink(on=True)]

    def _scan_finished(self, event: ScanFinished, now: float) -> list[WifiAction]:
        visible = set(event.ssids)
        found = tuple(ssid for ssid in self._config.known_ssids if ssid in visible)
        if found:
            self._candidates = found
            self._candidate_index = 0
            return self._connect_candidate(now)
        if now + self._config.rescan_interval_s < self._scan_deadline:
            self._next_scan_at = now + self._config.rescan_interval_s
            return []
        return self._open_access_point(now, print_credentials=False)

    def _connect_candidate(self, now: float) -> list[WifiAction]:
        self._state = WifiState.CLIENT_CONNECTING
        self._ssid = self._candidates[self._candidate_index]
        self._connect_deadline = now + self._config.connect_timeout_s
        self._retry_at = None
        return [ConnectClient(self._ssid)]

    def _connect_failed(self, now: float) -> list[WifiAction]:
        self._connect_deadline = None
        if self._lost:
            self._retry_at = now + self._config.retry_interval_s
            return []
        self._candidate_index += 1
        if self._candidate_index < len(self._candidates):
            return self._connect_candidate(now)
        return self._open_access_point(now, print_credentials=False)
