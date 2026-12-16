# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The device service: wires everything together and runs the main loop.

:class:`DeviceService` is what ``track-id-printer run`` starts. See
docs/architecture.md, section "Service", for the threads and what runs where.
In short: one asyncio loop ticks about 20 times per second and does all the
cheap work (gestures, track selection, LED, Wi-Fi state machine). Everything
that can block runs on a worker thread: receiving packets, reading
``export.pdb`` over NFS, printing and ``nmcli``.

Health: once the settings are loaded, the hardware is initialised and the
listener is running, and the main loop has then run for ``healthy_after_s``
seconds (ADR 0015: 30 s) without an unhandled error, the service calls
``report_healthy()`` exactly once. The default does nothing; on the device the
CLI passes the boot guard's signal (``--health-dir``).

On the Pro DJ Link ports the service receives through
:class:`~track_id_printer.prodj.listener.ProDjListener`, which cannot send, and
sends only through :class:`~track_id_printer.prodj.announcer.Announcer`: the
join sequence and keep-alives of a virtual device number, as broadcasts to port
50000, and only when an Ethernet interface is given. The NFS client talks to
the players' own NFS ports.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import math
import queue
import signal
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image

from track_id_printer import __version__
from track_id_printer.controller import RETRY_GUARD_S, PrintController
from track_id_printer.hardware.button import Gesture, GestureRecogniser, GestureSource
from track_id_printer.hardware.fake import FakeButton, FakeLed, FakeRtc
from track_id_printer.hardware.gpio import GpioButton, GpioLed
from track_id_printer.hardware.led import BreathingSpeed as LedSpeed
from track_id_printer.hardware.led import LedOutput, LedRing, choose_pattern
from track_id_printer.hardware.rtc import HwClock, RealTimeClock, RtcError
from track_id_printer.library.pdb import ExportDatabase
from track_id_printer.network.credentials import (
    WIFI_QR_CAPTION,
    credentials_receipt_lines,
    wifi_qr_payload,
)
from track_id_printer.network.manager import (
    FakeWifiManager,
    KnownNetwork,
    NmcliWifiManager,
    WifiManager,
)
from track_id_printer.network.wifi import (
    AccessPointFailed,
    ClientConnected,
    ClientConnectFailed,
    ClientLost,
    ConnectClient,
    PrintCredentials,
    ScanFinished,
    StartAccessPoint,
    StartScan,
    StopWifi,
    WifiAction,
    WifiConfig,
    WifiEvent,
    WifiState,
    WifiStateMachine,
)
from track_id_printer.printer import (
    BluetoothPrinter,
    PngPrinter,
    PrintInterruptedError,
    ProbedPrinter,
    ReceiptPrinter,
    SerialPrinter,
    UnconfiguredPrinter,
)
from track_id_printer.printer.bluetooth_setup import (
    BluetoothctlSetup,
    BluetoothDevice,
    BluetoothSetup,
    BluetoothSetupError,
    FakeBluetoothSetup,
    TrustRenewal,
)
from track_id_printer.printer.escpos import PrintDensity
from track_id_printer.printer.serial_printer import DEFAULT_PORT, FlowControl
from track_id_printer.privileged import DataPartition, PrivilegedActions
from track_id_printer.prodj.announcer import Announcer
from track_id_printer.prodj.host_check import PlayerHostCheck
from track_id_printer.prodj.listener import ListenerPorts, ProDjListener
from track_id_printer.prodj.packets import KeepAlive, Packet
from track_id_printer.prodj.packets import PlayerStatus as PlayerStatusPacket
from track_id_printer.selection import select_tracks
from track_id_printer.settings import (
    LoadStatus,
    PrinterTransport,
    Settings,
    SettingsStore,
    SettingsValidationError,
    provision_first_start,
    to_cooldown_s,
    to_event_name,
    to_receipt_layout,
    to_selection_settings,
)
from track_id_printer.settings.boot_file import apply_boot_file
from track_id_printer.sources import (
    ExportPdbFetcher,
    MetadataFetcher,
    ProDjLinkPdbSource,
    to_selection_inputs,
)
from track_id_printer.sources.prodj_pdb import DeliverFunction, FetchResult, MediumKey
from track_id_printer.status import (
    AnnouncerStatus,
    DeckStatus,
    MediaReadState,
    MediaStatus,
    PlayerStatus,
    PrinterStatus,
    PrintStatus,
    ServiceStatus,
    WifiStatus,
)
from track_id_printer.ticket import (
    ReceiptContent,
    ReceiptTrack,
    render_receipt,
    render_text_receipt,
)
from track_id_printer.update.apply import ApplyResult, apply_bundle
from track_id_printer.update.state import DEFAULT_ROOT, HEALTHY_RUN_S
from track_id_printer.update.target import device_target

if TYPE_CHECKING:
    from flask import Flask

    from track_id_printer.setup_ui import SetupHooks, WebHost
    from track_id_printer.setup_ui.updates import UpdateSupport

_LOGGER = logging.getLogger(__name__)

DEFAULT_SETTINGS_PATH: Final = Path("/data/settings/settings.json")
DEFAULT_ASSETS_DIR: Final = Path("/data/settings/assets")
"""Where the logo and other assets live next to the default settings file."""
DEFAULT_UPDATE_KEYS_DIR: Final = Path("/usr/local/share/track-id-printer/keys")
"""Where the image keeps the public keys that verify update bundles."""

EXIT_RESTART: Final = 75
"""Exit code of ``track-id-printer run`` after a requested restart (``EX_TEMPFAIL``).

``Restart=on-failure`` restarts the service on any non-zero code, and the unit also
lists the code in ``RestartForceExitStatus=`` so that it holds if ``Restart=`` changes.
"""

REBOOT_DELAY_S: Final = 2.0
"""Time between a finished update and the reboot, so that the web response goes out."""

RESTART_DELAY_S: Final = 1.0
"""Time between the request and the stop, so that the web response still goes out."""

WEB_PORT_DEVICE: Final = 80
WEB_PORT_FAKE_HARDWARE: Final = 8080

TICK_INTERVAL_S: Final = 0.05
"""Main loop period, 20 Hz: smooth LED fades and responsive gestures."""

WIFI_TICK_INTERVAL_S: Final = 1.0
LINK_POLL_INTERVAL_S: Final = 5.0
"""How often a connected Wi-Fi client link is checked for loss."""

RATE_WINDOW_S: Final = 60.0

RECENT_PRINTS: Final = 10
"""How many finished print jobs the status keeps."""

PROBE_INTERVAL_S: Final = 20.0
"""How often the reachability of an idle printer is checked (connect and close at once).

Often enough that a printer that was switched on is ready again within about 20
seconds, rare enough not to keep the 2.4 GHz band busy, which Bluetooth shares
with the Wi-Fi access point.
"""

PROBE_RETRY_S: Final = 5.0
"""After a failed check that does not yet make the printer unreachable, the next one follows.

Together with :data:`UNREACHABLE_AFTER_FAILURES` this confirms a single radio
drop-out quickly; once the printer is known to be unreachable,
:data:`PROBE_INTERVAL_S` applies again.
"""

UNREACHABLE_AFTER_FAILURES: Final = 2
"""Consecutive failed connections (probes or prints) before the printer counts as not reachable.

A single failure is common with Bluetooth printers and is gone at the next
check; one success resets the count at once. Only the state that follows from
this goes to the LED ring, the status page and the journal.
"""

PLAYER_TIMEOUT_S: Final = 10.0
"""A device that has not announced itself for this long is no longer listed."""

_DEFAULT_HEATING_DOTS: Final = 11
_DEFAULT_HEATING_TIME: Final = 80
_DEFAULT_HEATING_INTERVAL: Final = 2


class PrinterKind(enum.Enum):
    """Which printer back end to use."""

    SETTINGS = "settings"
    """The printer of the settings (Bluetooth or serial)."""
    PNG = "png"
    """PNG files, for the simulation and development."""


@dataclass(frozen=True, slots=True)
class ServiceOptions:
    """Command line level choices; everything else comes from the settings."""

    settings_path: Path = DEFAULT_SETTINGS_PATH
    assets_dir: Path | None = None
    """``None``: the ``assets`` directory next to the settings file."""
    printer: PrinterKind | None = None
    """``None``: PNG with fake hardware, the printer of the settings otherwise."""
    png_dir: Path = Path("receipts")
    serial_port: str = DEFAULT_PORT
    """The port of the serial transport."""
    fake_hardware: bool = False
    wifi: bool = True
    interface: str | None = None
    """Network interface of the DJ network; the listener binds to it when running as root.

    Only with an interface does the device announce itself there (see ``prodj/announcer.py``).
    """
    remount_data: bool = False
    """Remount ``/data`` read-write around every write (the device; see ``privileged.py``)."""
    set_host_name: bool = False
    """Apply the host name of the settings to the system through a privileged action."""
    web: bool = False
    """Serve the web interface on the Wi-Fi address (the CLI turns it on unless ``--no-web``)."""
    web_port: int | None = None
    """``None``: 80 on the device, 8080 with fake hardware; ``0`` picks a free port."""
    updates: bool = False
    """Offer the software update form in the web interface (the device, see ADR 0015)."""
    update_keys_dir: Path = DEFAULT_UPDATE_KEYS_DIR
    """Public keys that verify update bundles (read-only part of the image)."""
    update_root: Path = DEFAULT_ROOT
    """The data partition that holds the releases."""
    boot_file: Path | None = None
    """Text file with the printer address for a new device (``settings/boot_file.py``)."""

    @property
    def web_port_number(self) -> int:
        """The port of the web interface after applying the default."""
        if self.web_port is not None:
            return self.web_port
        return WEB_PORT_FAKE_HARDWARE if self.fake_hardware else WEB_PORT_DEVICE

    @property
    def printer_kind(self) -> PrinterKind:
        """The back end after applying the default."""
        if self.printer is not None:
            return self.printer
        return PrinterKind.PNG if self.fake_hardware else PrinterKind.SETTINGS


@dataclass(slots=True)
class Hardware:
    """The peripherals of the device."""

    button: GestureSource
    led: LedOutput
    rtc: RealTimeClock
    close: Callable[[], None] = field(default=lambda: None)
    """Releases pins; called at shutdown."""
    recogniser: GestureRecogniser | None = None
    """The button's gesture recogniser, so that a settings change can reach it."""


HardwareFactory = Callable[[Settings], Hardware]


def create_fake_hardware(settings: Settings) -> Hardware:
    """Peripherals without hardware; gestures come from :meth:`DeviceService.inject_gesture`."""
    now = datetime.now()  # the fake clock pair only has to agree with itself
    recogniser = GestureRecogniser(double_press_enabled=settings.tracklist.enabled)
    return Hardware(FakeButton(recogniser), FakeLed(), FakeRtc(now, now), recogniser=recogniser)


def create_gpio_hardware(settings: Settings) -> Hardware:
    """GPIO button and LED ring and the ``hwclock`` RTC (needs the ``pi`` extra)."""
    recogniser = GestureRecogniser(double_press_enabled=settings.tracklist.enabled)
    button = GpioButton(recogniser)
    try:
        led = GpioLed()
    except BaseException:
        button.close()
        raise

    def close() -> None:
        led.close()
        button.close()

    return Hardware(button, led, HwClock(), close, recogniser)


# --- Printing off the loop ---------------------------------------------------------------


class PrintWorker:
    """Prints on its own thread, one job at a time; errors are recorded, not raised.

    Implements :class:`~track_id_printer.printer.ReceiptPrinter`, but returns a
    future immediately, so the controller (and with it the main loop) never
    waits for the printer.

    For a printer that can be probed (:class:`~track_id_printer.printer.ProbedPrinter`)
    it also keeps the printer's reachability: :meth:`probe_if_due` queues a
    probe on the same thread while no receipt is waiting, so a probe and a
    print never compete for the printer's channel. Every print counts as a
    probe as well. The printer is :attr:`ready` once a connection succeeded and
    until :data:`UNREACHABLE_AFTER_FAILURES` connections in a row failed; before
    the first success it is not. That state is a hint for the LED ring and the
    status page, not a gate: a press prints regardless.
    """

    def __init__(
        self,
        printer: ReceiptPrinter,
        wall_clock: Callable[[], datetime],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Wrap ``printer``; the thread starts with the first job or probe."""
        self._printer = printer
        self._wall_clock = wall_clock
        self._clock = clock
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="printer")
        self._lock = threading.Lock()
        self._pending = 0
        self._last: PrintStatus | None = None
        self._recent: deque[PrintStatus] = deque(maxlen=RECENT_PRINTS)
        self._probing = False
        self._next_probe = -math.inf
        self._reachable: bool | None = None
        self._reachability_at: datetime | None = None
        self._reachability_detail = ""
        self._failures = 0

    @property
    def busy(self) -> bool:
        """Whether a job is queued or running (a probe does not count)."""
        with self._lock:
            return self._pending > 0

    @property
    def last(self) -> PrintStatus | None:
        """The outcome of the last finished job."""
        with self._lock:
            return self._last

    @property
    def recent(self) -> tuple[PrintStatus, ...]:
        """The outcomes of the last jobs, newest first."""
        with self._lock:
            return tuple(reversed(self._recent))

    @property
    def checked(self) -> bool:
        """Whether the printer's reachability is checked (it can be probed)."""
        with self._lock:
            return isinstance(self._printer, ProbedPrinter)

    @property
    def ready(self) -> bool:
        """Whether the printer counts as reachable (or is not checked); a hint, not a gate."""
        with self._lock:
            return not isinstance(self._printer, ProbedPrinter) or self._reachable is True

    def printer_status(self, backend: str) -> PrinterStatus:
        """Return the status of the printer for ``backend`` (the name shown)."""
        with self._lock:
            printer = self._printer
            probed = isinstance(printer, ProbedPrinter)
            return PrinterStatus(
                backend=backend,
                busy=self._pending > 0,
                last=self._last,
                target=printer.target if isinstance(printer, ProbedPrinter) else "",
                checked=probed,
                reachable=self._reachable if probed else None,
                reachability_at=self._reachability_at if probed else None,
                reachability_detail=self._reachability_detail if probed else "",
                ready=not probed or self._reachable is True,
            )

    def print_receipt(self, image: Image.Image) -> Future[PrintStatus]:
        """Queue the receipt; the future yields the outcome and never raises."""
        with self._lock:
            self._pending += 1
        try:
            return self._executor.submit(self._run, image)
        except BaseException:
            with self._lock:
                self._pending -= 1
            raise

    def probe_if_due(self, now: float) -> bool:
        """Queue a reachability probe if one is due and no receipt is waiting; return whether."""
        with self._lock:
            printer = self._printer
            if (
                not isinstance(printer, ProbedPrinter)
                or self._probing
                or self._pending
                or now < self._next_probe
            ):
                return False
            self._probing = True
        try:
            self._executor.submit(self._probe, printer)
        except RuntimeError:  # shut down
            with self._lock:
                self._probing = False
            return False
        return True

    def replace_printer(self, printer: ReceiptPrinter) -> None:
        """Use ``printer`` from the next job on (new printer settings); a running job finishes.

        The reachability starts over: unknown until the new printer is probed,
        which is due at once.
        """
        with self._lock:
            self._printer = printer
            self._reachable = None
            self._reachability_at = None
            self._reachability_detail = ""
            self._failures = 0
            self._next_probe = -math.inf

    def close(self) -> None:
        """Drop queued jobs; a running one ends on its own."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _run(self, image: Image.Image) -> PrintStatus:
        with self._lock:
            printer = self._printer
        connected: bool | None = None
        try:
            result = printer.print_receipt(image)
            outcome = PrintStatus(True, self._wall_clock(), str(result))
            connected = True
        except Exception as error:  # A broken printer must not stop the service.
            _LOGGER.exception("printing failed")
            outcome = PrintStatus(
                False,
                self._wall_clock(),
                f"{type(error).__name__}: {error}",
                interrupted=isinstance(error, PrintInterruptedError),
            )
            if isinstance(error, OSError):
                connected = False  # the printer could not be reached or the link broke
        with self._lock:
            self._pending -= 1
            self._last = outcome
            self._recent.append(outcome)
        if connected is not None:
            self._note_reachability(printer, connected, "" if connected else outcome.detail)
        else:
            with self._lock:
                # No probe right behind a print: the channel needs its settle time.
                self._next_probe = max(self._next_probe, self._clock() + PROBE_RETRY_S)
        return outcome

    def _probe(self, printer: ProbedPrinter) -> None:
        with self._lock:
            if self._pending:
                # A receipt was queued after this probe: the print goes first.
                self._probing = False
                return
        detail = ""
        try:
            printer.probe()
        except OSError as error:
            detail = f"{type(error).__name__}: {error}"
        except Exception as error:  # A broken probe must not stop the printer thread.
            _LOGGER.exception("probing the printer failed")
            detail = f"{type(error).__name__}: {error}"
        finally:
            with self._lock:
                self._probing = False
        self._note_reachability(printer, not detail, detail)

    def _note_reachability(self, printer: ReceiptPrinter, reachable: bool, detail: str) -> None:
        """Record the outcome of a connection to ``printer`` (a probe or a print).

        One success makes the printer reachable at once; it counts as not
        reachable only after :data:`UNREACHABLE_AFTER_FAILURES` failures in a row.
        """
        with self._lock:
            if printer is not self._printer or not isinstance(printer, ProbedPrinter):
                return  # replaced meanwhile, or nothing to check
            before = self._reachable
            if reachable:
                self._failures = 0
                self._reachable = True
                self._reachability_at = self._wall_clock()
                self._reachability_detail = ""
                delay = PROBE_INTERVAL_S
            else:
                self._failures += 1
                if self._failures >= UNREACHABLE_AFTER_FAILURES:
                    self._reachable = False
                    self._reachability_at = self._wall_clock()
                    self._reachability_detail = detail
                    delay = PROBE_INTERVAL_S
                else:
                    delay = PROBE_RETRY_S
            self._next_probe = self._clock() + delay
            failures = self._failures
        # Only the change goes to the journal, not every probe.
        if reachable and before is not True:
            again = " again" if before is False else ""
            _LOGGER.info("printer reachable%s: %s", again, printer.target)
        elif not reachable and failures >= UNREACHABLE_AFTER_FAILURES and before is not False:
            _LOGGER.warning("printer not reachable: %s (%s)", printer.target, detail)
        elif not reachable:
            _LOGGER.debug("printer check failed (%d): %s (%s)", failures, printer.target, detail)


class RateLimiter:
    """At most ``limit`` receipts within any ``window_s`` seconds."""

    def __init__(self, limit: int, window_s: float = RATE_WINDOW_S) -> None:
        """Create a limiter that has seen nothing yet."""
        if limit < 1:
            raise ValueError("the limit must be at least 1")
        self._limit = limit
        self._window_s = window_s
        self._times: deque[float] = deque()

    def set_limit(self, limit: int) -> None:
        """Change the limit; receipts already counted stay counted."""
        if limit < 1:
            raise ValueError("the limit must be at least 1")
        self._limit = limit

    def allow(self, now: float) -> bool:
        """Whether another receipt may be printed at ``now``."""
        while self._times and now - self._times[0] >= self._window_s:
            self._times.popleft()
        return len(self._times) < self._limit

    def record(self, now: float) -> None:
        """Count a printed receipt."""
        self._times.append(now)


# --- Media read state --------------------------------------------------------------------


class _TrackingFetcher:
    """Passes everything to the real fetcher and remembers what happened to each medium."""

    def __init__(self, inner: MetadataFetcher) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self._states: dict[MediumKey, tuple[MediaReadState, str | None]] = {}
        self._loading = False

    @property
    def loading(self) -> bool:
        with self._lock:
            return self._loading

    def media(self) -> tuple[MediaStatus, ...]:
        with self._lock:
            return tuple(
                MediaStatus(key[0], key[1], state, error)
                for key, (state, error) in sorted(self._states.items())
            )

    def bind(self, deliver: DeliverFunction) -> None:
        def record(key: MediumKey, result: FetchResult, now: float) -> None:
            with self._lock:
                if isinstance(result, ExportDatabase):
                    self._states[key] = (MediaReadState.READY, None)
                else:
                    self._states[key] = (
                        MediaReadState.FAILED,
                        f"{type(result).__name__}: {result}",
                    )
            deliver(key, result, now)

        self._inner.bind(record)

    def request(self, host: str, slot: int, key: MediumKey) -> None:
        with self._lock:
            previous = self._states.get(key)
            # A refetch keeps showing the database that is already loaded.
            if previous is None or previous[0] is not MediaReadState.READY:
                self._states[key] = (MediaReadState.READING, None)
        self._inner.request(host, slot, key)

    def set_loading(self, loading: bool) -> None:
        with self._lock:
            self._loading = loading
        self._inner.set_loading(loading)

    def close(self) -> None:
        self._inner.set_loading(False)  # A paused pacer would keep the worker thread waiting.
        close = getattr(self._inner, "close", None)
        if callable(close):
            close()


# --- The service -------------------------------------------------------------------------


def _noop() -> None:
    return None


AnnouncerFactory = Callable[[str, Callable[[], float]], Announcer]
"""Builds the announcer for an interface name and the service clock."""


HostCheckFactory = Callable[[str], Callable[[KeepAlive], bool]]
"""Creates the check for the address of a player (given the DJ interface)."""


def _create_announcer(interface: str, clock: Callable[[], float]) -> Announcer:
    return Announcer(interface, clock=clock)


def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        _LOGGER.warning("time zone %s is unknown here; using UTC", name)
        return None


_FAILURE_EVENTS: Final[dict[type[WifiAction], WifiEvent]] = {
    StartScan: ScanFinished(()),
    ConnectClient: ClientConnectFailed(),
    StartAccessPoint: AccessPointFailed(),
}


class DeviceService:
    """Runs the device: see the module docstring.

    All arguments after ``options`` are for tests and the later web interface;
    the defaults are the real device.
    """

    def __init__(
        self,
        options: ServiceOptions = ServiceOptions(),
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] | None = None,
        hardware_factory: HardwareFactory | None = None,
        printer: ReceiptPrinter | None = None,
        wifi_manager: WifiManager | None = None,
        fetcher: MetadataFetcher | None = None,
        listener_ports: ListenerPorts | None = None,
        report_healthy: Callable[[], None] = _noop,
        healthy_after_s: float = HEALTHY_RUN_S,
        set_system_clock: Callable[[datetime], None] | None = None,
        privileged: PrivilegedActions | None = None,
        announcer_factory: AnnouncerFactory = _create_announcer,
        bluetooth_setup: BluetoothSetup | None = None,
        host_check_factory: HostCheckFactory = PlayerHostCheck,
    ) -> None:
        """Create the service; nothing is opened until :meth:`start` (or :meth:`run`)."""
        self._options = options
        self._clock = clock
        self._wall_clock_override = wall_clock
        self._hardware_factory = hardware_factory or (
            create_fake_hardware if options.fake_hardware else create_gpio_hardware
        )
        self._printer_override = printer
        self._wifi_manager_override = wifi_manager
        self._fetcher_override = fetcher
        self._listener_ports = listener_ports or ListenerPorts()
        self._report_healthy = report_healthy
        self._healthy_after_s = healthy_after_s
        self._healthy_due: float | None = None
        self._announcer_factory = announcer_factory
        self._host_check_factory = host_check_factory
        self._bluetooth_setup = bluetooth_setup or (
            FakeBluetoothSetup() if options.fake_hardware else BluetoothctlSetup()
        )
        self._bluetooth_lock = threading.Lock()
        self._trust = TrustRenewal(self._bluetooth_setup, self._bluetooth_lock, clock=clock)

        self._started = False
        self._shut_down = False
        self._healthy_reported = False
        self._clock_set = True
        self._clock_lock = threading.Lock()
        self._started_at = 0.0
        self._gestures: queue.SimpleQueue[Gesture] = queue.SimpleQueue()
        self._tick_errors: set[str] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._stop_requested = threading.Event()

        # Set up by start().
        self.privileged = privileged or PrivilegedActions()
        # The sandbox (ProtectClock=) kills the service on clock_settime, so the
        # clock is set by a privileged action.
        self._set_system_clock = set_system_clock or self.privileged.set_clock
        self.data_partition = DataPartition(self.privileged)
        remount = options.remount_data
        self.store = SettingsStore(
            options.settings_path,
            assets_dir=options.assets_dir,
            before_write=self.data_partition.before_write if remount else None,
            after_write=self.data_partition.after_write if remount else None,
        )
        self._settings: Settings | None = None
        self._hardware: Hardware | None = None
        self._ring: LedRing | None = None
        self._fetch: _TrackingFetcher | None = None
        self._source: ProDjLinkPdbSource | None = None
        self._controller: PrintController | None = None
        self._print_worker: PrintWorker | None = None
        self._limiter: RateLimiter | None = None
        self._queued_print: Future[PrintStatus] | None = None
        # Receipt of the last press until its outcome is counted for cooldown and rate limit.
        self._listener: ProDjListener | None = None
        self._announcer: Announcer | None = None
        self._wifi_manager: WifiManager | None = None
        self._wifi: WifiStateMachine | None = None
        self._wifi_config: WifiConfig | None = None
        self._wifi_lock = threading.Lock()
        self._wifi_events: queue.SimpleQueue[WifiEvent] = queue.SimpleQueue()
        self._wifi_executor: ThreadPoolExecutor | None = None
        self._system_executor: ThreadPoolExecutor | None = None
        self._applied_host_name: str | None = None
        self._web: WebHost | None = None
        self._hooks: SetupHooks | None = None
        self._client_address: str | None = None
        """Set by the Wi-Fi thread: the address on the client network, while connected."""
        self._devices: dict[int, tuple[PlayerStatus, float]] = {}
        self._devices_lock = threading.Lock()
        # Last packet (keep-alive or status) per device and whether it counts as lost; for the log.
        self._activity: dict[int, float] = {}
        self._lost: set[int] = set()
        self._status_seen: set[int] = set()
        self._last_dj_packet: float | None = None
        self._pending_settings: Settings | None = None
        self._settings_lock = threading.Lock()
        self._restart_requested = False
        self._zone: ZoneInfo | None = None
        self._wifi_next_tick = 0.0
        self._link_next_poll = 0.0
        self._link_poll_running = False

    # --- lifecycle -----------------------------------------------------------------------

    @property
    def settings(self) -> Settings:
        """The settings the service runs with."""
        if self._settings is None:
            raise RuntimeError("the service is not started")
        return self._settings

    @property
    def listener_ports(self) -> ListenerPorts:
        """The UDP ports the listener is bound to."""
        if self._listener is None:
            raise RuntimeError("the service is not started")
        return self._listener.bound_ports

    def start(self) -> None:
        """Load the settings, set up everything, start the threads and report healthy."""
        if self._started:
            raise RuntimeError("the service is already started")
        self._started = True
        now = self._clock()
        self._started_at = now
        try:
            self._start(now)
        except BaseException:
            self.shutdown()
            raise

    def _start(self, now: float) -> None:
        settings = self._load_settings()
        self._settings = settings
        hardware = self._hardware_factory(settings)
        self._hardware = hardware
        self._load_rtc(hardware.rtc)

        self._zone = _zone(settings.system.time_zone)
        wall_clock = self._wall_clock_override or (
            lambda: datetime.now(self._zone).replace(tzinfo=None)  # naive local time
        )
        self._wall_clock = wall_clock

        behaviour = settings.behaviour
        self._ring = LedRing(
            hardware.led,
            brightness=behaviour.led_brightness_percent / 100,
            speed=LedSpeed[behaviour.led_breathing.name],
        )
        self._limiter = RateLimiter(behaviour.rate_limit_per_minute)

        self._layout = to_receipt_layout(settings, self.store.assets_dir)
        self._print_worker = PrintWorker(
            self._build_printer(settings), wall_clock, clock=self._clock
        )
        self._trust.want(self._trust_target(settings))
        self._fetch = _TrackingFetcher(self._fetcher_override or ExportPdbFetcher())
        host_check = (
            self._host_check_factory(self._options.interface)
            if self._options.interface is not None
            else None
        )
        self._source = ProDjLinkPdbSource(self._fetch, host_check)
        self._selection_settings = to_selection_settings(settings)
        self._controller = PrintController(
            self._source,
            self._print_worker,
            self._layout,
            self._selection_settings,
            to_cooldown_s(settings),
            event_name=to_event_name(settings),
            wall_clock=wall_clock,
            tracklist_enabled=settings.tracklist.enabled,
            tracklist_length=settings.tracklist.length,
        )

        interface = self._options.interface
        if interface is not None:
            # Created before the listener, which hands it every packet.
            self._announcer = self._announcer_factory(interface, self._clock)
        self._listener = ProDjListener(
            self._on_packet,
            ports=self._listener_ports,
            interface=interface,
            clock=self._clock,
        )
        self._listener.start()
        _LOGGER.info("listening on UDP ports %s", self._listener.bound_ports)
        if self._announcer is not None:
            self._announcer.start()
            _LOGGER.info("taking part in the DJ network on %s", interface)
        else:
            _LOGGER.info("no DJ network interface given; not taking part (players may stay silent)")

        self._healthy_due = now + self._healthy_after_s

        self._system_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="system")
        self._apply_host_name(settings.network.host_name)
        if self._options.wifi:
            self._start_wifi(settings, now)
            if self._options.web:
                self._start_web()
        else:
            _LOGGER.info("Wi-Fi is disabled")
            if self._options.web:
                _LOGGER.warning("the web interface is only served on Wi-Fi; it is not started")

    def _load_settings(self) -> Settings:
        result = self.store.load()
        _LOGGER.info("settings: %s", result.status.value)
        for problem in result.problems:
            _LOGGER.warning("settings problem: %s", problem)
        settings = provision_first_start(result.settings)
        settings = self._apply_boot_file(settings)
        # Never overwrite a file that could not be read, and leave a migrated file
        # alone until the user saves, so that a rollback can still read it (ADR 0015).
        writable = result.status in (LoadStatus.LOADED, LoadStatus.DEFAULTS_NO_FILE)
        if settings != result.settings and writable:
            try:
                self.store.save(settings)
                _LOGGER.info("generated and saved the first-start values")
            except (OSError, SettingsValidationError) as error:
                _LOGGER.warning("cannot save the first-start values: %s", error)
        return settings

    def _apply_boot_file(self, settings: Settings) -> Settings:
        """Take the printer address from the boot partition while the settings have none."""
        path = self._options.boot_file
        if path is None:
            return settings
        updated, problems = apply_boot_file(settings, path)
        for problem in problems:
            _LOGGER.warning("%s: %s", path, problem)
        if updated != settings:
            _LOGGER.info(
                "printer address %s (channel %d) taken from %s",
                updated.printer.bluetooth_address,
                updated.printer.bluetooth_channel,
                path,
            )
        return updated

    def _load_rtc(self, rtc: RealTimeClock) -> None:
        try:
            rtc.load_system_time()
            _LOGGER.info("system time loaded from the real-time clock")
        except RtcError as error:
            _LOGGER.warning("cannot load the time from the real-time clock: %s", error)
            self._set_clock_known(False)
        else:
            self._set_clock_known(True)

    def _set_clock_known(self, known: bool) -> None:
        with self._clock_lock:
            self._clock_set = known

    def _build_printer(self, settings: Settings) -> ReceiptPrinter:
        if self._printer_override is not None:
            return self._printer_override
        if self._options.printer_kind is PrinterKind.PNG:
            _LOGGER.info("printer: PNG files in %s", self._options.png_dir)
            return PngPrinter(self._options.png_dir)
        printer = settings.printer
        density = None
        if printer.heating_time is not None and printer.heating_dots is not None:
            density = PrintDensity(
                heating_dots=printer.heating_dots,
                heating_time=printer.heating_time,
                heating_interval=_DEFAULT_HEATING_INTERVAL,
            )
        if printer.transport is PrinterTransport.SERIAL:
            _LOGGER.info(
                "printer: serial %s at %d baud",
                self._options.serial_port,
                printer.serial_speed_baud,
            )
            return SerialPrinter(
                port=self._options.serial_port,
                baud_rate=printer.serial_speed_baud,
                flow_control=FlowControl.NONE,
                paper_width_dots=printer.paper_width_dots,
                density=density,
                feed_lines=printer.feed_lines,
                with_cut=printer.cutter,
            )
        if not printer.bluetooth_address:
            _LOGGER.warning("printer: Bluetooth, but no printer address is set")
            return UnconfiguredPrinter()
        _LOGGER.info(
            "printer: Bluetooth %s, channel %d",
            printer.bluetooth_address,
            printer.bluetooth_channel,
        )
        return BluetoothPrinter(
            printer.bluetooth_address,
            channel=printer.bluetooth_channel,
            paper_width_dots=printer.paper_width_dots,
            density=density,
            feed_lines=printer.feed_lines,
            with_cut=printer.cutter,
        )

    def _trust_target(self, settings: Settings) -> str:
        """Return the printer address to keep trusted in ``bluetoothd``, or empty for none."""
        printer = settings.printer
        if (
            self._options.printer_kind is not PrinterKind.SETTINGS
            or printer.transport is not PrinterTransport.BLUETOOTH
        ):
            return ""
        return printer.bluetooth_address

    def _tick_trust(self, now: float) -> None:
        """Start a due renewal of the printer's trust on the system thread."""
        if self._system_executor is None:
            return
        address = self._trust.due(now)
        if address is not None:
            with contextlib.suppress(RuntimeError):  # shut down
                self._system_executor.submit(self._trust.run, address)

    def _printer_backend(self) -> str:
        """Return the name of the back end for the status: ``png`` or the transport."""
        if self._options.printer_kind is PrinterKind.PNG:
            return PrinterKind.PNG.value
        return self.settings.printer.transport.value

    @staticmethod
    def _wifi_config_from(settings: Settings) -> WifiConfig:
        network = settings.network
        known = sorted(network.wifi, key=lambda entry: -entry.priority)
        return WifiConfig(
            known_ssids=tuple(entry.ssid for entry in known),
            access_point_ssid=network.ap_name,
            access_point_password=network.ap_password,
            access_point_window_s=network.ap_window_min * 60.0,
        )

    def _start_wifi(self, settings: Settings, now: float) -> None:
        network = settings.network
        country = network.wifi_country
        if country is None:
            _LOGGER.warning("no Wi-Fi country set; using the world regulatory domain (00)")
        self._wifi_config = self._wifi_config_from(settings)
        manager = self._wifi_manager_override
        if manager is None:
            if self._options.fake_hardware:
                manager = FakeWifiManager()
            else:
                manager = NmcliWifiManager(country=country or "00")
        self._wifi_manager = manager
        self._wifi = WifiStateMachine(self._wifi_config)
        self._wifi_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wifi")
        # Queued first, so the profiles exist before the first scan connects to one.
        self._wifi_executor.submit(self._sync_profiles, settings)
        self._wifi_next_tick = now + WIFI_TICK_INTERVAL_S
        with self._wifi_lock:
            actions = self._wifi.start(now)
        self._dispatch_wifi(actions)

    def _report_health(self) -> None:
        try:
            self._report_healthy()
        except Exception:
            _LOGGER.exception("report_healthy failed")
        self._healthy_reported = True

    async def run(self, *, install_signal_handlers: bool = True) -> None:
        """Start, run the main loop until SIGTERM, SIGINT or :meth:`request_stop`, shut down."""
        self.start()
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        self._loop, self._stop_event = loop, stop
        if self._stop_requested.is_set():
            stop.set()
        installed: list[signal.Signals] = []
        if install_signal_handlers:
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self._on_signal, sig)
                installed.append(sig)
        _LOGGER.info("running")
        try:
            while not stop.is_set():
                began = self._clock()
                self._safe_tick(began)
                delay = max(0.0, TICK_INTERVAL_S - (self._clock() - began))
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=delay)
        finally:
            for sig in installed:
                loop.remove_signal_handler(sig)
            self._loop = self._stop_event = None
            self.shutdown()

    def request_stop(self) -> None:
        """Ask the loop to end; safe to call from any thread."""
        self._stop_requested.set()
        loop, stop = self._loop, self._stop_event
        if loop is not None and stop is not None:
            with contextlib.suppress(RuntimeError):  # The loop is already closed.
                loop.call_soon_threadsafe(stop.set)

    def _on_signal(self, sig: signal.Signals) -> None:
        _LOGGER.info("received %s, shutting down", sig.name)
        self.request_stop()

    def shutdown(self) -> None:
        """Release everything; safe to call more than once."""
        if self._shut_down:
            return
        self._shut_down = True
        if self._web is not None:
            self._web.close()
        if self._announcer is not None:
            self._announcer.stop()
        if self._listener is not None:
            self._listener.stop()
        if self._fetch is not None:
            self._fetch.close()
        if self._wifi_executor is not None:
            self._wifi_executor.shutdown(wait=False, cancel_futures=True)
        if self._system_executor is not None:
            self._system_executor.shutdown(wait=False, cancel_futures=True)
        if self._print_worker is not None:
            # A receipt that is already being printed is finished (the interpreter waits for it).
            self._print_worker.close()
        if self._hardware is not None:
            try:
                self._hardware.led.set_brightness(0.0)
                self._hardware.close()
            except Exception:
                _LOGGER.exception("releasing the hardware failed")
        _LOGGER.info("stopped")

    # --- the tick ------------------------------------------------------------------------

    def _safe_tick(self, now: float) -> None:
        try:
            self.tick(now)
        except Exception as error:
            # A bug in one tick must not stop the device; log each distinct error once.
            message = f"{type(error).__name__}: {error}"
            if message not in self._tick_errors:
                self._tick_errors.add(message)
                _LOGGER.exception("tick failed")

    def tick(self, now: float) -> None:
        """One pass of the main loop at monotonic time ``now``; the loop calls it at 20 Hz."""
        controller, hardware = self._require_started()
        self._apply_pending_settings(now)
        self._settle_print(now)
        gestures = list(self._drain_injected())
        gestures.extend(hardware.button.poll())
        for gesture in gestures:
            try:
                self._handle_gesture(gesture, now)
            except Exception:
                _LOGGER.exception("handling %s failed", gesture.value)
        controller.observe(now)
        assert self._print_worker  # noqa: S101
        self._print_worker.probe_if_due(now)
        self._tick_trust(now)
        self._log_lost_players(now)
        self._tick_wifi(now)
        self._tick_led(now)
        if (
            not self._healthy_reported
            and self._healthy_due is not None
            and now >= self._healthy_due
        ):
            self._report_health()

    def _require_started(self) -> tuple[PrintController, Hardware]:
        if self._controller is None or self._hardware is None:
            raise RuntimeError("the service is not started")
        return self._controller, self._hardware

    def _drain_injected(self) -> list[Gesture]:
        drained: list[Gesture] = []
        while True:
            try:
                drained.append(self._gestures.get_nowait())
            except queue.Empty:
                return drained

    def _handle_gesture(self, gesture: Gesture, now: float) -> None:
        _LOGGER.info("button: %s", gesture.value)
        if gesture is Gesture.SINGLE:
            self._press(now, tracklist=False)
        elif gesture is Gesture.DOUBLE:
            if self.settings.tracklist.enabled:
                self._press(now, tracklist=True)
        elif self._wifi is None:
            _LOGGER.info("Wi-Fi is disabled; the long press does nothing")
        else:
            with self._wifi_lock:
                actions = self._wifi.request_access_point(now)
            self._dispatch_wifi(actions)

    def _press(self, now: float, *, tracklist: bool) -> None:
        assert self._controller and self._limiter and self._print_worker  # noqa: S101
        self._settle_print(now)
        # A receipt whose outcome is not settled yet also counts as busy: the
        # worker may already report idle while its future is still completing.
        if self._print_worker.busy or self._queued_print is not None:
            _LOGGER.info("press ignored: the printer is still printing")
            return
        if not self._print_worker.ready:
            # Only a hint (the LED ring is dark): the printer may be back already.
            _LOGGER.info("the printer was not reachable at the last check; trying anyway")
        if not self._limiter.allow(now):
            _LOGGER.info("press ignored: rate limit reached")
            return
        # The print worker only queues the receipt: the cooldown and the rate limit start
        # when the outcome is known (_settle_print), not at the press.
        if tracklist:
            result = self._controller.press_tracklist(now, defer_cooldown=True)
            outcome, printed, queued = result.outcome, result.printed, result.printer_result
        else:
            press = self._controller.press(now, defer_cooldown=True)
            outcome, printed, queued = press.outcome, press.printed, press.printer_result
        _LOGGER.info("press: %s", outcome.value)
        if printed and isinstance(queued, Future):
            self._queued_print = queued

    def _settle_print(self, now: float) -> None:
        """Count a finished receipt of a press for the cooldown and the rate limit.

        - Transferred: the regular cooldown and one receipt against the limit.
        - Link broke while sending: the same, because part of it may be on paper
          and a second receipt right away would be a duplicate.
        - Never reached the printer: only a short guard against a double press;
          the limit is not touched, so the next press may try again.
        """
        queued = self._queued_print
        if queued is None or not queued.done():
            return
        self._queued_print = None
        assert self._controller and self._limiter  # noqa: S101
        try:
            status = queued.result()
        except BaseException:  # cancelled at shutdown; the worker itself never raises
            status = None
        if status is not None and (status.ok or status.interrupted):
            self._controller.start_cooldown(now)
            self._limiter.record(now)
        else:
            _LOGGER.info("the receipt did not reach the printer; counting it as not printed")
            self._controller.start_cooldown(now, RETRY_GUARD_S)

    def inject_gesture(self, gesture: Gesture) -> None:
        """Handle ``gesture`` at the next tick, as if the button had produced it (any thread)."""
        self._gestures.put(gesture)

    def _tick_led(self, now: float) -> None:
        assert self._controller and self._limiter and self._print_worker and self._ring  # noqa: S101
        wifi_state = self._wifi.state if self._wifi is not None else None
        self._ring.pattern = choose_pattern(
            printable=bool(self._controller.selection(now).tracks) and self._print_worker.ready,
            cooldown=(
                self._controller.cooldown_running(now)
                or self._print_worker.busy
                or self._queued_print is not None
                or not self._limiter.allow(now)
            ),
            access_point_open=wifi_state is WifiState.ACCESS_POINT,
            paper_out=False,  # Neither printer back end can read a paper sensor.
        )
        self._ring.update(now)

    # --- Wi-Fi ---------------------------------------------------------------------------

    def _tick_wifi(self, now: float) -> None:
        wifi = self._wifi
        if wifi is None:
            return
        actions: list[WifiAction] = []
        poll = False
        with self._wifi_lock:
            while True:
                try:
                    event = self._wifi_events.get_nowait()
                except queue.Empty:
                    break
                actions.extend(wifi.on_event(event, now))
            if now >= self._wifi_next_tick:
                self._wifi_next_tick = now + WIFI_TICK_INTERVAL_S
                actions.extend(wifi.tick(now))
            if (
                wifi.state is WifiState.CLIENT_CONNECTED
                and not self._link_poll_running
                and now >= self._link_next_poll
            ):
                self._link_next_poll = now + LINK_POLL_INTERVAL_S
                self._link_poll_running = poll = True
        self._dispatch_wifi(actions)
        if poll and self._wifi_executor is not None:
            self._wifi_executor.submit(self._poll_link)
        self._tick_web()

    def _dispatch_wifi(self, actions: list[WifiAction]) -> None:
        for action in actions:
            _LOGGER.info("wifi: %s", type(action).__name__)
            if isinstance(action, PrintCredentials):
                self._print_credentials(action)
            elif self._wifi_executor is not None:
                self._wifi_executor.submit(self._run_wifi_action, action)

    def _apply_host_name(self, name: str) -> None:
        """Set the system host name on a worker thread (once per value)."""
        if (
            not self._options.set_host_name
            or name == self._applied_host_name
            or self._system_executor is None
        ):
            return
        self._applied_host_name = name
        self._system_executor.submit(self._set_host_name, name)

    def _set_host_name(self, name: str) -> None:
        try:
            self.privileged.set_hostname(name)
            _LOGGER.info("host name set to %s", name)
        except Exception:
            _LOGGER.exception("setting the host name failed")
            self._applied_host_name = None  # try again at the next change

    def _sync_profiles(self, settings: Settings) -> None:
        """Create, update and delete the NetworkManager profiles of the known networks."""
        assert self._wifi_manager  # noqa: S101
        network = settings.network
        try:
            self._wifi_manager.set_country(network.wifi_country or "00")
            self._wifi_manager.sync_known_networks(
                [KnownNetwork(entry.ssid, entry.password) for entry in network.wifi]
            )
        except Exception:
            _LOGGER.exception("syncing the known Wi-Fi networks failed")

    def _run_wifi_action(self, action: WifiAction) -> None:
        assert self._wifi_manager  # noqa: S101
        if isinstance(action, (ConnectClient, StartAccessPoint, StopWifi)):
            self._client_address = None  # the client connection is replaced or gone
        try:
            events = self._wifi_manager.execute(action)
        except Exception:
            _LOGGER.exception("wifi action %s failed", type(action).__name__)
            failure = _FAILURE_EVENTS.get(type(action))
            events = (failure,) if failure is not None else ()
        if any(isinstance(event, ClientConnected) for event in events):
            self._refresh_client_address()
        for event in events:
            self._wifi_events.put(event)

    def _refresh_client_address(self) -> None:
        """Ask the manager for the client address (on the Wi-Fi thread: it may run ``nmcli``)."""
        assert self._wifi_manager  # noqa: S101
        try:
            self._client_address = self._wifi_manager.client_address()
        except Exception:
            _LOGGER.exception("reading the Wi-Fi address failed")
            self._client_address = None

    def _poll_link(self) -> None:
        assert self._wifi_manager  # noqa: S101
        try:
            if self._wifi_manager.link_is_up():
                self._refresh_client_address()  # a DHCP renewal may have changed it
            else:
                self._client_address = None
                self._wifi_events.put(ClientLost())
        except Exception:
            _LOGGER.exception("checking the Wi-Fi link failed")
        finally:
            self._link_poll_running = False

    def _print_credentials(self, action: PrintCredentials) -> None:
        assert self._print_worker  # noqa: S101
        lines = credentials_receipt_lines(action.ssid, action.password, action.address)
        receipt = render_text_receipt(
            lines,
            self._layout,
            qr_data=wifi_qr_payload(action.ssid, action.password),
            qr_caption=WIFI_QR_CAPTION,
        )
        self._print_worker.print_receipt(receipt)

    def note_activity(self) -> None:
        """Report web interface use: keeps the open access point open for another window."""
        if self._wifi is not None:
            with self._wifi_lock:
                self._wifi.note_activity(self._clock())

    # --- web interface hosting -----------------------------------------------------------

    @property
    def hooks(self) -> SetupHooks:
        """Return the hooks the web interface calls (see ``device_hooks.py``)."""
        if self._hooks is None:
            # Imported here: the web framework is only loaded when it is needed.
            from track_id_printer.device_hooks import DeviceHooks

            self._hooks = DeviceHooks(self)
        return self._hooks

    @property
    def web_url(self) -> str | None:
        """Where the web interface is served right now, or ``None``."""
        return self._web.url if self._web is not None else None

    def _start_web(self) -> None:
        from track_id_printer.setup_ui import WebHost

        port = self._options.web_port_number
        self._web = WebHost(self._create_web_app, port=port)
        _LOGGER.info("web interface follows the Wi-Fi state on port %d", port)

    def _create_web_app(self, host: str) -> Flask:
        """Build the web application for ``host``; refuses addresses that reach Ethernet."""
        from track_id_printer.setup_ui import create_app

        return create_app(
            self.store,
            assets_dir=self.store.assets_dir,
            hooks=self.hooks,
            host=host,
            updates=self.update_support() if self._options.updates else None,
        )

    # --- software update -----------------------------------------------------------------

    def update_support(self) -> UpdateSupport:
        """Return what the web interface needs to install an update bundle."""
        from track_id_printer.setup_ui.updates import UpdateSupport

        return UpdateSupport(
            apply=self._apply_update,
            dj_link_seen_within=self.dj_link_seen_within,
            request_reboot=self._schedule_reboot,
        )

    def _apply_update(self, bundle: Path) -> ApplyResult:
        """Verify and install ``bundle``; the data partition is writable meanwhile."""
        options = self._options
        with self.data_partition.writable() if options.remount_data else contextlib.nullcontext():
            return apply_bundle(
                bundle,
                keys_dir=options.update_keys_dir,
                target=device_target(),
                root=options.update_root,
            )

    def _schedule_reboot(self) -> None:
        """Reboot shortly from now through the privileged action."""
        timer = threading.Timer(REBOOT_DELAY_S, self._reboot_now)
        timer.daemon = True
        timer.start()

    def _reboot_now(self) -> None:
        try:
            self.privileged.reboot()
        except Exception:
            _LOGGER.exception("rebooting after the update failed")

    def _tick_web(self) -> None:
        """Tell the web host where it should be served, from the Wi-Fi state.

        A known network: the address the network gave the Wi-Fi interface. The
        access point: its fixed address. Otherwise nowhere. The host refuses
        wildcard and link-local addresses on its own, so Ethernet is never served.
        """
        web, wifi, manager = self._web, self._wifi, self._wifi_manager
        if web is None or wifi is None or manager is None:
            return
        state = wifi.state
        host: str | None = None
        if state is WifiState.CLIENT_CONNECTED:
            host = self._client_address
        elif state is WifiState.ACCESS_POINT:
            host = manager.access_point_address()
        web.set_address(host)

    # --- settings reload -----------------------------------------------------------------

    def settings_changed(self, settings: Settings) -> None:
        """Queue new, saved settings; the main loop applies them at its next tick (any thread)."""
        with self._settings_lock:
            self._pending_settings = settings

    def _apply_pending_settings(self, now: float) -> None:
        with self._settings_lock:
            settings, self._pending_settings = self._pending_settings, None
        if settings is None:
            return
        try:
            self._apply_settings(settings, now)
        except Exception:
            _LOGGER.exception("applying the new settings failed; a restart applies them")

    def _apply_settings(self, settings: Settings, now: float) -> None:
        """Reload settings into the running parts; a restart is not needed for any of them.

        Changed without a restart: behaviour (cooldown, rate limit, mid-track
        window, LED, tracklist), receipt layout and event name, printer
        options, time zone, Wi-Fi (known networks, country, access point name,
        password and window for the next opening), host name. Not changed:
        a receipt that is already printing, an open access point and the
        client connection in progress.
        """
        controller, hardware = self._require_started()
        assert self._ring and self._limiter and self._print_worker  # noqa: S101
        old = self._settings
        self._settings = settings
        behaviour = settings.behaviour
        self._ring.configure(
            brightness=behaviour.led_brightness_percent / 100,
            speed=LedSpeed[behaviour.led_breathing.name],
        )
        self._limiter.set_limit(behaviour.rate_limit_per_minute)
        self._layout = to_receipt_layout(settings, self.store.assets_dir)
        self._selection_settings = to_selection_settings(settings)
        controller.reconfigure(
            layout=self._layout,
            selection_settings=self._selection_settings,
            cooldown_s=to_cooldown_s(settings),
            event_name=to_event_name(settings),
            tracklist_enabled=settings.tracklist.enabled,
            tracklist_length=settings.tracklist.length,
        )
        if hardware.recogniser is not None:
            hardware.recogniser.double_press_enabled = settings.tracklist.enabled
        self._zone = _zone(settings.system.time_zone)
        if old is None or settings.printer != old.printer:
            self._print_worker.replace_printer(self._build_printer(settings))
        self._trust.want(self._trust_target(settings))
        self._apply_network_settings(settings, old)
        _LOGGER.info("settings applied")

    def _apply_network_settings(self, settings: Settings, old: Settings | None) -> None:
        self._apply_host_name(settings.network.host_name)
        wifi, manager = self._wifi, self._wifi_manager
        if wifi is None or manager is None or self._wifi_executor is None:
            return
        config = self._wifi_config_from(settings)
        if config != self._wifi_config:
            self._wifi_config = config
            with self._wifi_lock:
                wifi.update_config(config)
        network, before = settings.network, old.network if old is not None else None
        if before is None or (network.wifi, network.wifi_country) != (
            before.wifi,
            before.wifi_country,
        ):
            self._wifi_executor.submit(self._sync_profiles, settings)

    # --- restart and factory reset -------------------------------------------------------

    @property
    def restart_requested(self) -> bool:
        """Whether the loop ended because a restart was requested."""
        return self._restart_requested

    def request_restart(self) -> None:
        """Stop the loop shortly from now so that the process can exit with :data:`EXIT_RESTART`.

        The delay lets the web response that triggered the restart go out. The
        caller of :meth:`run` decides about the exit code; systemd starts the
        service again.
        """
        self._restart_requested = True
        timer = threading.Timer(RESTART_DELAY_S, self.request_stop)
        timer.daemon = True
        timer.start()
        _LOGGER.info("restart requested")

    def factory_reset(self) -> None:
        """Delete the settings file and all assets (in one write window), then restart.

        Raises :class:`OSError` if something cannot be deleted; the service then
        keeps running.
        """
        self.store.erase()
        _LOGGER.warning("factory reset: settings and assets deleted")
        self.request_restart()

    # --- for the web interface -----------------------------------------------------------

    def status(self) -> ServiceStatus:
        """Return the current status; safe to call from another thread."""
        assert self._source and self._controller and self._print_worker  # noqa: S101
        assert self._fetch and self._limiter  # noqa: S101
        now = self._clock()
        snapshot = self._source.snapshot(now)
        selection = select_tracks(
            to_selection_inputs(snapshot),
            mixer_present=snapshot.mixer_present,
            settings=self._selection_settings,
        )
        selected = {track.device_number for track in selection.tracks}
        decks = tuple(
            DeckStatus(
                device_number=enriched.deck.device_number,
                reason=selection.reasons[enriched.deck.device_number],
                selected=enriched.deck.device_number in selected,
                playing=enriched.deck.status.is_playing,
                on_air=enriched.deck.status.on_air,
                tempo_master=enriched.deck.status.tempo_master,
                title=enriched.track.title if enriched.track else None,
                artist=enriched.track.artist if enriched.track else None,
            )
            for enriched in snapshot.decks
        )
        return ServiceStatus(
            version=__version__,
            uptime_s=now - self._started_at,
            decks=decks,
            mixer_present=snapshot.mixer_present,
            printable=bool(selection.tracks),
            cooldown_running=self._controller.cooldown_running(now),
            rate_limited=not self._limiter.allow(now),
            media=self._fetch.media(),
            media_paused=self._fetch.loading,
            printer=self._printer_status(),
            wifi=self._wifi_status(now),
            healthy_reported=self._healthy_reported,
            players=self._players(now),
            recent_prints=self._print_worker.recent,
            announcer=self._announcer_status(),
            clock_set=self._clock_known(),
        )

    def _clock_known(self) -> bool:
        with self._clock_lock:
            return self._clock_set

    def _announcer_status(self) -> AnnouncerStatus | None:
        if self._announcer is None:
            return None
        snapshot = self._announcer.snapshot()
        return AnnouncerStatus(
            state=snapshot.state.value,
            device_number=snapshot.device_number,
            address=str(snapshot.address) if snapshot.address is not None else None,
            collisions=snapshot.collisions,
            last_collision_number=snapshot.last_collision_number,
            last_error=snapshot.last_error,
        )

    def _printer_status(self) -> PrinterStatus:
        assert self._print_worker  # noqa: S101
        trust, detail = self._trust.state
        return replace(
            self._print_worker.printer_status(self._printer_backend()),
            trust=trust.value,
            trust_detail=detail,
        )

    def _wifi_status(self, now: float) -> WifiStatus:
        wifi, config = self._wifi, self._wifi_config
        if wifi is None or config is None:
            return WifiStatus(enabled=False, state="disabled")
        deadline = wifi.access_point_deadline
        return WifiStatus(
            enabled=True,
            state=wifi.state.value,
            access_point_ssid=wifi.access_point_ssid,
            access_point_remaining_s=max(0.0, deadline - now) if deadline is not None else None,
            web_url=self.web_url,
        )

    def test_print(self) -> Future[PrintStatus]:
        """Print a sample receipt with the current layout; the future yields the outcome."""
        assert self._print_worker  # noqa: S101
        content = ReceiptContent(
            tracks=(
                ReceiptTrack(title="Test Print", artist="Sample Artist", bpm=128.0, is_master=True),
            ),
            printed_at=self._wall_clock(),
            event_name=self.settings.receipt.active.event_name,
        )
        return self._print_worker.print_receipt(render_receipt(content, self._layout))

    def scan_bluetooth(self) -> tuple[BluetoothDevice, ...]:
        """Search for Bluetooth devices nearby; blocks for the search (a web request thread).

        Raises :class:`BluetoothSetupError` if it fails or another search or
        trust step is running.
        """
        if not self._bluetooth_lock.acquire(blocking=False):
            raise BluetoothSetupError("another Bluetooth search is running; try again shortly")
        try:
            devices = self._bluetooth_setup.scan()
        finally:
            self._bluetooth_lock.release()
        _LOGGER.info("Bluetooth search found %d device(s)", len(devices))
        return devices

    def trust_bluetooth(self, address: str) -> None:
        """Trust the device ``address`` in ``bluetoothd``; raises :class:`BluetoothSetupError`."""
        if not self._bluetooth_lock.acquire(blocking=False):
            raise BluetoothSetupError("a Bluetooth search is running; try again shortly")
        try:
            self._bluetooth_setup.trust(address)
        finally:
            self._bluetooth_lock.release()
        self._trust.note_trusted(address)
        _LOGGER.info("Bluetooth device %s trusted", address)

    def set_clock(self, moment: datetime) -> bool:
        """Set the system clock to ``moment`` (timezone-aware) and store it in the RTC.

        Raises :class:`ValueError` for a naive time and :class:`OSError` if the
        system clock cannot be set (needs root). Returns whether the RTC was
        written; a failure there is logged but does not undo the system clock.
        """
        if moment.tzinfo is None:
            raise ValueError("the time must carry a time zone")
        self._set_system_clock(moment)
        _LOGGER.info("system clock set")
        self._set_clock_known(True)
        return self.store_clock_to_rtc()

    def store_clock_to_rtc(self) -> bool:
        """Write the system clock to the RTC (also after an NTP sync); return success."""
        if self._hardware is None:
            raise RuntimeError("the service is not started")
        try:
            self._hardware.rtc.store_system_time()
        except RtcError as error:
            _LOGGER.warning("cannot store the time in the real-time clock: %s", error)
            return False
        return True

    # --- packets -------------------------------------------------------------------------

    def _on_packet(self, packet: Packet, now: float) -> None:
        assert self._source  # noqa: S101
        announcer = self._announcer
        if announcer is not None and announcer.observe(packet, now):
            return  # The device's own keep-alive, looped back: not a device on the network.
        self._last_dj_packet = now
        self._log_activity(packet, now)
        if isinstance(packet, KeepAlive):
            device = PlayerStatus(
                device_number=packet.device_number,
                name=packet.name,
                kind="mixer" if packet.is_mixer else "player",
                address=str(packet.ip),
            )
            with self._devices_lock:
                self._devices[packet.device_number] = (device, now)
        self._source.handle_packet(packet, now)

    def _log_activity(self, packet: Packet, now: float) -> None:
        """Log the first status of a player and a player that is back; never per packet."""
        if isinstance(packet, KeepAlive):
            number, address, name = packet.device_number, str(packet.ip), packet.name
        elif isinstance(packet, PlayerStatusPacket):
            number, address, name = packet.device_number, None, None
        else:
            return
        with self._devices_lock:
            previous = self._activity.get(number)
            self._activity[number] = now
            was_lost = number in self._lost
            self._lost.discard(number)
            first_status = (
                isinstance(packet, PlayerStatusPacket) and number not in self._status_seen
            )
            if first_status:
                self._status_seen.add(number)
            known = self._devices.get(number)
        if was_lost and previous is not None:
            _LOGGER.info("device %d is back after %.0f s", number, now - previous)
        if first_status:
            if known is not None:
                _LOGGER.info(
                    "first status packet from device %d (%s, %s)",
                    number,
                    known[0].name,
                    known[0].address,
                )
            else:
                _LOGGER.info("first status packet from device %d (no keep-alive heard yet)", number)
        elif previous is None and address is not None:
            _LOGGER.info("device %d (%s) announced itself at %s", number, name, address)

    def _log_lost_players(self, now: float) -> None:
        """Log a device that has been silent for :data:`PLAYER_TIMEOUT_S`, once."""
        with self._devices_lock:
            lost = [
                (number, now - seen)
                for number, seen in sorted(self._activity.items())
                if number not in self._lost and now - seen > PLAYER_TIMEOUT_S
            ]
            self._lost.update(number for number, _ in lost)
        for number, silent in lost:
            _LOGGER.warning("device %d lost: no keep-alive or status for %.0f s", number, silent)

    def dj_link_seen_within(self, seconds: float) -> bool:
        """Whether any Pro DJ Link device was heard on Ethernet within ``seconds``."""
        last = self._last_dj_packet
        return last is not None and 0 <= self._clock() - last <= seconds

    def _players(self, now: float) -> tuple[PlayerStatus, ...]:
        with self._devices_lock:
            return tuple(
                device
                for number, (device, seen) in sorted(self._devices.items())
                if 0 <= now - seen <= PLAYER_TIMEOUT_S
            )
