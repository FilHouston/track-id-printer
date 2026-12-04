# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command line entry point.

The device service is not implemented yet; see docs/roadmap.md. The
``simulate`` subcommand runs a scenario on a normal computer.
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
from pathlib import Path

from track_id_printer import __version__
from track_id_printer.simulation import ScenarioError, Simulator, load_scenario

EXIT_SCENARIO_ERROR = 2


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser for the command line interface."""
    parser = argparse.ArgumentParser(
        prog="track-id-printer",
        description="Print the currently playing track from a Pro DJ Link network.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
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
        help="run in real time; Enter presses the button, q and Enter quits",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line interface and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "simulate":
        return _simulate(args.scenario, args.out, interactive=args.interactive)
    parser.print_help()
    return 0


def _simulate(scenario_path: Path, out_dir: Path, *, interactive: bool) -> int:
    try:
        scenario = load_scenario(scenario_path)
    except ScenarioError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_SCENARIO_ERROR
    simulator = Simulator(scenario, out_dir)
    if interactive:
        print("Enter = press the button, q + Enter = quit", file=sys.stderr)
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
