# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command line entry point.

``run`` starts the device service, ``simulate`` runs a scenario on a normal
computer, ``web`` serves the setup web interface for development and
``--self-check`` verifies an installation without touching any hardware
(ADR 0015).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import queue
import sys
import threading
from pathlib import Path

from track_id_printer import __version__
from track_id_printer.hardware.button import Gesture
from track_id_printer.printer.serial_printer import DEFAULT_PORT as DEFAULT_SERIAL_PORT
from track_id_printer.selfcheck import run_self_check
from track_id_printer.service import (
    DEFAULT_SETTINGS_PATH,
    DEFAULT_UPDATE_KEYS_DIR,
    EXIT_RESTART,
    DeviceService,
    PrinterKind,
    ServiceOptions,
)
from track_id_printer.settings.boot_file import DEFAULT_BOOT_FILE
from track_id_printer.simulation import ScenarioError, Simulator, load_scenario
from track_id_printer.update.state import DEFAULT_ROOT, report_healthy

EXIT_FAILURE = 1
EXIT_SCENARIO_ERROR = 2
EXIT_BIND_ERROR = 2

_SYSLOG_PRIORITY = {
    logging.DEBUG: 7,
    logging.INFO: 6,
    logging.WARNING: 4,
    logging.ERROR: 3,
    logging.CRITICAL: 2,
}


class JournalFormatter(logging.Formatter):
    """Prefix lines with the syslog priority, which journald reads from stderr.

    journald adds the timestamp itself, so none is written.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Format one record as ``<priority>logger: message``."""
        priority = _SYSLOG_PRIORITY.get(record.levelno, 6)
        text = f"{record.name}: {record.getMessage()}"
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        # journald makes one entry per line; every line needs its own priority.
        return "\n".join(f"<{priority}>{line}" for line in text.splitlines())


def configure_logging() -> None:
    """Log to stderr; without timestamps and with priorities when run by systemd."""
    handler = logging.StreamHandler(sys.stderr)
    if os.environ.get("INVOCATION_ID"):
        handler.setFormatter(JournalFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser for the command line interface."""
    parser = argparse.ArgumentParser(
        prog="track-id-printer",
        description="Print the currently playing track from a Pro DJ Link network.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="import everything, load the settings and render a sample receipt; no hardware",
    )
    parser.add_argument(
        "--check-settings",
        type=Path,
        default=DEFAULT_SETTINGS_PATH,
        metavar="PATH",
        help=f"settings file for --self-check (default: {DEFAULT_SETTINGS_PATH})",
    )
    commands = parser.add_subparsers(dest="command", metavar="command")
    run = commands.add_parser(
        "run",
        help="run the device: listen to the players, react to the button, print",
        description="Run the device service until SIGTERM or SIGINT.",
    )
    run.add_argument(
        "--settings",
        type=Path,
        default=DEFAULT_SETTINGS_PATH,
        help=f"settings file (default: {DEFAULT_SETTINGS_PATH})",
    )
    run.add_argument(
        "--assets", type=Path, default=None, help="assets directory (default: next to the settings)"
    )
    run.add_argument(
        "--printer",
        choices=[kind.value for kind in PrinterKind],
        default=None,
        help="printer back end: the printer of the settings (Bluetooth or serial) or PNG files "
        "(default: png with --fake-hardware, settings otherwise)",
    )
    run.add_argument(
        "--boot-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="text file with the printer address for a new device, read at start "
        f"(the image passes {DEFAULT_BOOT_FILE}); off by default",
    )
    run.add_argument(
        "--serial-port",
        default=DEFAULT_SERIAL_PORT,
        help=f"port of the serial transport (default: {DEFAULT_SERIAL_PORT})",
    )
    run.add_argument(
        "--png-dir",
        type=Path,
        default=Path("receipts"),
        help="directory for PNG receipts (default: ./receipts)",
    )
    run.add_argument(
        "--fake-hardware",
        action="store_true",
        help="no GPIO, RTC or real Wi-Fi (the web interface is served on 127.0.0.1); "
        "stdin: Enter = press, d = double press, l = long press",
    )
    run.add_argument("--no-wifi", action="store_true", help="do not manage Wi-Fi")
    run.add_argument(
        "--no-web",
        action="store_true",
        help="do not serve the web interface (it is otherwise served on the Wi-Fi address only)",
    )
    run.add_argument(
        "--web-port",
        type=int,
        default=None,
        metavar="PORT",
        help="port of the web interface (default: 80, or 8080 with --fake-hardware)",
    )
    run.add_argument(
        "--interface",
        default=None,
        help="network interface of the DJ network (bound with SO_BINDTODEVICE; needs CAP_NET_RAW)",
    )
    run.add_argument(
        "--remount-data",
        action="store_true",
        help="remount /data read-write around every write through the privileged actions of "
        "the image (the device; needs polkit and tip-action@.service)",
    )
    run.add_argument(
        "--updates",
        action="store_true",
        help="offer the software update form (verifies bundles with the keys in --update-keys-dir, "
        "installs below --update-root, reboots through the privileged action of the image)",
    )
    run.add_argument(
        "--update-keys-dir",
        type=Path,
        default=DEFAULT_UPDATE_KEYS_DIR,
        help=f"public keys that verify update bundles (default: {DEFAULT_UPDATE_KEYS_DIR})",
    )
    run.add_argument(
        "--update-root",
        type=Path,
        default=DEFAULT_ROOT,
        help=f"data partition that holds the releases (default: {DEFAULT_ROOT})",
    )
    run.add_argument(
        "--set-host-name",
        action="store_true",
        help="apply the host name of the settings to the system (the device; needs the "
        "hostname-<name> privileged action of the image)",
    )
    run.add_argument(
        "--health-dir",
        type=Path,
        default=None,
        help="report healthy to the update boot guard in this directory (ADR 0015)",
    )
    simulate = commands.add_parser(
        "simulate",
        help="run a scenario without network or hardware and write receipts as PNG files",
        description="Replay a scenario file and write the printed receipts as PNG files.",
    )
    simulate.add_argument("scenario", type=Path, help="scenario file (TOML)")
    simulate.add_argument(
        "--out", type=Path, default=Path("out"), help="directory for the PNG files (default: ./out)"
    )
    simulate.add_argument(
        "--interactive",
        action="store_true",
        help="run in real time; Enter presses the button, d = double press, l = long press "
        "(credentials receipt with a pretend access point), q = quit",
    )
    web = commands.add_parser(
        "web",
        help="serve the setup web interface for development (no printer, no device service)",
        description="Serve the setup web interface with fake hooks. Settings are read from "
        "and written to the given file.",
    )
    web.add_argument("--settings", type=Path, required=True, help="settings file (JSON)")
    web.add_argument("--assets", type=Path, help="assets directory (default: next to the file)")
    web.add_argument("--host", default="127.0.0.1", help="IP address to bind (default: 127.0.0.1)")
    web.add_argument("--port", type=int, default=8080, help="port (default: 8080)")
    web.add_argument(
        "--force-all-interfaces",
        action="store_true",
        help="allow wildcard and link-local addresses (never on a device)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line interface and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_check:
        return _self_check(args.check_settings)
    if args.command == "run":
        return _run(args)
    if args.command == "simulate":
        return _simulate(args.scenario, args.out, interactive=args.interactive)
    if args.command == "web":
        return _web(args)
    parser.print_help()
    return 0


def _self_check(settings_path: Path) -> int:
    problems = run_self_check(settings_path)
    for problem in problems:
        print(f"self-check: {problem}", file=sys.stderr)
    if problems:
        return EXIT_FAILURE
    print("self-check: ok")
    return 0


def _noop() -> None:
    """Do nothing."""


def _run(args: argparse.Namespace) -> int:
    configure_logging()
    options = ServiceOptions(
        settings_path=args.settings,
        assets_dir=args.assets,
        printer=PrinterKind(args.printer) if args.printer else None,
        png_dir=args.png_dir,
        serial_port=args.serial_port,
        boot_file=args.boot_file,
        fake_hardware=args.fake_hardware,
        wifi=not args.no_wifi,
        interface=args.interface,
        remount_data=args.remount_data,
        set_host_name=args.set_host_name,
        updates=args.updates,
        update_keys_dir=args.update_keys_dir,
        update_root=args.update_root,
        web=not args.no_web,
        web_port=args.web_port,
    )
    report = _noop
    if args.health_dir is not None:
        health_dir: Path = args.health_dir

        def report() -> None:
            report_healthy(health_dir)

    service = DeviceService(options, report_healthy=report)
    if args.fake_hardware and sys.stdin is not None:
        _feed_gestures(service)
    try:
        asyncio.run(service.run())
    except Exception:
        logging.getLogger(__name__).exception("the service failed")
        return EXIT_FAILURE
    # A requested restart (web interface) ends with a code that systemd restarts on.
    return EXIT_RESTART if service.restart_requested else 0


def _feed_gestures(service: DeviceService) -> None:
    """Turn stdin lines into gestures (fake hardware): Enter, ``d`` and ``l``."""
    gestures = {"": Gesture.SINGLE, "d": Gesture.DOUBLE, "l": Gesture.LONG}

    def read() -> None:
        for line in sys.stdin:
            gesture = gestures.get(line.strip().lower())
            if gesture is not None:
                service.inject_gesture(gesture)

    threading.Thread(target=read, name="stdin-gestures", daemon=True).start()


def _web(args: argparse.Namespace) -> int:
    # Imported here so that the other commands do not load the web framework.
    from track_id_printer.settings import SettingsStore
    from track_id_printer.setup_ui import BindError, FakeHooks, create_app, serve

    settings_path: Path = args.settings
    store = SettingsStore(settings_path, assets_dir=args.assets)
    hooks = FakeHooks(on_factory_reset=lambda: settings_path.unlink(missing_ok=True))
    try:
        app = create_app(
            store,
            assets_dir=store.assets_dir,
            hooks=hooks,
            host=args.host,
            force_all_interfaces=args.force_all_interfaces,
        )
    except BindError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BIND_ERROR
    print(f"Serving on http://{args.host}:{args.port}/ (Ctrl+C stops)", file=sys.stderr)
    with contextlib.suppress(KeyboardInterrupt):
        serve(app, port=args.port)
    return 0


def _simulate(scenario_path: Path, out_dir: Path, *, interactive: bool) -> int:
    try:
        scenario = load_scenario(scenario_path)
    except ScenarioError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_SCENARIO_ERROR
    simulator = Simulator(scenario, out_dir)
    if interactive:
        print(
            "Enter = press the button, d = double press, l = long press, q = quit "
            "(each followed by Enter)",
            file=sys.stderr,
        )
        result = simulator.run_interactive(_stdin_keys())
    else:
        result = simulator.run()
    print(f"{len(result.files)} receipt(s) written to {out_dir}")
    return 0


def _stdin_keys() -> queue.Queue[str | None]:
    """Read stdin lines on a daemon thread; the end of input is reported as ``None``."""
    keys: queue.Queue[str | None] = queue.Queue()

    def read() -> None:
        for line in sys.stdin:
            keys.put(line)
        keys.put(None)

    threading.Thread(target=read, daemon=True).start()
    return keys


if __name__ == "__main__":
    raise SystemExit(main())
