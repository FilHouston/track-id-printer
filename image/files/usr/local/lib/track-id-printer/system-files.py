#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apply the system files of the current release at boot (ADR 0022).

Runs as ``tip-system-files.service`` early in the boot: after ``/data`` is
mounted, before ``sysinit.target`` and ``nftables.service``, so before polkit,
NetworkManager, the boot guard and the application. It copies the
allow-listed system files that the current release carries over the image's
files. The root file system is an overlay in RAM, so the copies are gone at
the next boot and applied again from whatever release is current then; a
rollback therefore restores the previous release's files, and a release
without system files leaves the image's own.

All logic is in two modules that the image build installs next to this
script, verbatim copies of the application's ``update/system_files.py``
(``tip_system_files``) and ``update/state.py`` (``tip_update_state``). They
are imported from this script's own directory, never from ``/data``. Standard
library only.

Which release: ``current``, unless the boot guard is going to roll back at
this boot (a trial that already used up its boots); then ``previous``, so the
application that starts gets its own system files. The decision is the
guard's own pure function, computed here without writing anything.

Floor: the image carries the oldest release version whose system files it
accepts (``system-files-floor``, written by the image build, by default the
image's own version). An older release, for example one that code running as
``tip`` put on the data partition from an old signed bundle, gets no system
files: the image's own stay. A bundle cannot change the floor.

Before anything is written, the release's ``manifest.json`` is verified
against its ``manifest.sig`` with the image's update keys, and every file
against the manifest. Any failure leaves the image's files in place. If a
unit file changed, systemd reloads its units and queues the default target
again, so that dependencies added by the new units are followed in this boot;
if a sysctl file changed, it is applied.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

# The vendored modules live next to this file, not on the data partition.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tip_system_files as system_files
import tip_update_state as state

KEYS_DIR: Final = Path("/usr/local/share/track-id-printer/keys")
FLOOR_FILE: Final = Path("/usr/local/share/track-id-printer/system-files-floor")
MAX_FLOOR_BYTES: Final = 128
OPENSSL: Final = "/usr/bin/openssl"
SYSTEMCTL: Final = "/usr/bin/systemctl"
SYSTEMD_SYSCTL: Final = "/usr/lib/systemd/systemd-sysctl"
SCRATCH_DIR: Final = Path("/run")
COMMAND_TIMEOUT_S: Final = 60.0

Runner = Callable[[Sequence[str]], int]
"""Runs a command (never through a shell) and returns its exit status."""


def run_command(args: Sequence[str]) -> int:
    """Run ``args`` and return the exit status; a missing program or a timeout is a failure."""
    try:
        return subprocess.run(  # noqa: S603  # fixed argument list, no shell
            list(args), check=False, timeout=COMMAND_TIMEOUT_S
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return -1


def log(message: str) -> None:
    """Write one line to the journal (standard output of the unit)."""
    print(f"system-files: {message}", flush=True)


@dataclass(frozen=True, slots=True)
class Environment:
    """Everything the step touches, so tests can point it at temporary directories."""

    root: Path = state.DEFAULT_ROOT
    keys_dir: Path = KEYS_DIR
    floor_file: Path = FLOOR_FILE
    target_root: Path = Path("/")
    owner: tuple[int, int] | None = (0, 0)
    runner: Runner = run_command
    verify: system_files.Verifier | None = field(default=None)

    def verifier(self) -> system_files.Verifier:
        """Return the signature check: injected, or OpenSSL with the image's keys."""
        if self.verify is not None:
            return self.verify
        return system_files.openssl_verifier(
            self.keys_dir, openssl=OPENSSL, scratch_dir=SCRATCH_DIR
        )


def read_floor(path: Path) -> str | None:
    """Return the image's floor version, or ``None`` if the file is missing or invalid."""
    try:
        with path.open("rb") as handle:
            text = handle.read(MAX_FLOOR_BYTES + 1).decode("ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text if system_files.version_key(text) is not None else None


def select_release(root: Path) -> str | None:
    """Return the release whose system files apply at this boot, or ``None``."""
    current = state.link_version(root, "current")
    if current is None:
        return None
    decision = state.decide_boot(
        state.read_state(root), previous_usable=state.previous_usable(root)
    )
    if decision.action is state.BootAction.ROLL_BACK:
        return state.link_version(root, "previous")
    return current


def run_apply(env: Environment) -> int:
    """Apply the system files of the selected release; see the module docstring."""
    version = select_release(env.root)
    if version is None or not state.is_complete(env.root, version):
        log("no complete release installed; the image's system files stay")
        return 0
    floor = read_floor(env.floor_file)
    if floor is None:
        log(f"no valid floor version in {env.floor_file}; the image's system files stay")
        return 0
    if not system_files.is_at_least(version, floor):
        log(
            f"release {version} is older than {floor}, the oldest release whose system "
            "files this image accepts; the image's system files stay"
        )
        return 0
    release = state.release_dir(env.root, version)
    files = system_files.load_release_files(release, version, env.verifier())
    if files is None:
        log(f"release {version} carries no system files; the image's system files stay")
        return 0
    changed = system_files.install_files(files, env.target_root, owner=env.owner)
    for path in changed:
        log(f"installed {path} from release {version}")
    if not changed:
        log(f"the {len(files)} system files of release {version} are already in place")
    status = 0
    if any(path.startswith(system_files.SYSTEMD_UNIT_DIR) for path in changed):
        if env.runner([SYSTEMCTL, "daemon-reload"]) != 0:
            log("systemctl daemon-reload failed")
            status = 1
        # Jobs queued before the reload keep the dependencies they were queued
        # with; queueing the default target again follows the new ones.
        elif env.runner([SYSTEMCTL, "start", "--no-block", "default.target"]) != 0:
            log("queueing default.target again failed")
            status = 1
    sysctl = [path for path in changed if path.startswith(system_files.SYSCTL_DIR)]
    if sysctl and env.runner([SYSTEMD_SYSCTL, *sysctl]) != 0:
        log("applying the sysctl files failed")
        status = 1
    return status


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(
        description="Apply the system files of the current release (ADR 0022)."
    )
    parser.add_argument("command", choices=("apply",))
    parser.add_argument("--data-dir", type=Path, default=state.DEFAULT_ROOT)
    parser.add_argument("--keys-dir", type=Path, default=KEYS_DIR)
    parser.add_argument("--floor-file", type=Path, default=FLOOR_FILE)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return the exit status."""
    args = build_parser().parse_args(argv)
    env = Environment(root=args.data_dir, keys_dir=args.keys_dir, floor_file=args.floor_file)
    try:
        return run_apply(env)
    except (system_files.SystemFilesError, state.StateError, OSError) as error:
        log(f"not applied: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
