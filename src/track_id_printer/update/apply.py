# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Applying an update bundle to the data partition (ADR 0015).

Everything happens below an injectable ``root`` (default ``/data``):

1. Stage and check: signature, manifest, target, version, ``min_version``,
   free space, payload hashes. Nothing outside ``staging/`` changes.
2. Install into ``releases/<version>``: virtual environment, wheels, self-check,
   ``manifest.json`` with ``manifest.sig`` and, for a bundle of format 2, the
   system files below ``system/`` (applied at boot by the image, ADR 0022), a
   full sync, ``COMPLETE`` last. The environment is created with
   ``--system-site-packages``: ``gpiozero`` and ``lgpio`` come from the Raspberry Pi
   OS packages and are not part of a bundle (ADR 0015, implementation notes).
3. Switch: ``previous``, then the state ``trial``, then ``current`` (one atomic
   rename). Superseded releases are removed.

Any failure before the switch removes the half-built release and leaves
``current`` untouched. The caller (web interface) refuses an update while a DJ
set is running and starts the reboot afterwards (ADR 0015, "Process").
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from track_id_printer.update.bundle import (
    APPLICATION_NAME,
    MAX_BUNDLE_BYTES,
    BundleError,
    BundleReader,
    verify_with_keys,
)
from track_id_printer.update.commands import CommandRunner, run_command
from track_id_printer.update.manifest import (
    Manifest,
    ManifestError,
    Target,
    Version,
    parse_manifest,
)
from track_id_printer.update.state import (
    COMPLETE_MARKER,
    DEFAULT_ROOT,
    RELEASES_DIR,
    UpdateState,
    atomic_write,
    begin_trial,
    fsync_directory,
    link_version,
    prune_releases,
    release_dir,
    switch_link,
    write_state,
)
from track_id_printer.update.system_files import MANIFEST_FILE, SIGNATURE_FILE, SYSTEM_DIR

STAGING_DIR: Final = "staging"
SELF_CHECK_ARGS: Final = ("-m", "track_id_printer", "--self-check")
LOW_PRIORITY: Final = ("nice", "-n", "19", "ionice", "-c", "3")
"""Prefix for the heavy steps so an update does not disturb a running service."""

VENV_ARGS: Final = ("-m", "venv", "--system-site-packages")
"""Arguments of ``python`` that create a release's environment (see the module docstring)."""

VENV_TIMEOUT_S: Final = 300.0
PIP_TIMEOUT_S: Final = 900.0
SELF_CHECK_TIMEOUT_S: Final = 120.0
FREE_SPACE_FACTOR: Final = 3
FREE_SPACE_MARGIN: Final = 32 * 1024 * 1024


class UpdateError(Exception):
    """An update did not happen."""


class UpdateRejected(UpdateError):
    """A check failed; nothing on the device was changed except ``staging/``."""


class UpdateFailed(UpdateError):
    """The installation failed; the half-built release was removed, ``current`` is untouched."""


@dataclass(frozen=True, slots=True)
class ApplyResult:
    """What an update did."""

    version: str
    previous_version: str | None
    key_id: str
    trial: bool
    """``True`` if a trial boot follows (there is a previous release to fall back to)."""


def required_free_bytes(manifest: Manifest) -> int:
    """Space needed for the staged files, the installed environment and temporary files."""
    sizes = [item.size for item in manifest.files] + [item.size for item in manifest.system]
    return sum(sizes) * FREE_SPACE_FACTOR + FREE_SPACE_MARGIN


def check_manifest(
    manifest: Manifest,
    *,
    signing_key_id: str,
    target: Target,
    installed: Version | None,
    expected_name: str = APPLICATION_NAME,
) -> None:
    """Decide whether a signed, parsed manifest may be installed here (pure)."""
    if manifest.key_id != signing_key_id:
        raise UpdateRejected(
            f"manifest names key {manifest.key_id!r} but key {signing_key_id!r} signed it"
        )
    if manifest.name != expected_name:
        raise UpdateRejected(f"bundle is for {manifest.name!r}, not {expected_name!r}")
    if manifest.target != target:
        raise UpdateRejected(f"bundle target {manifest.target} does not match device {target}")
    if installed is None:
        return
    if manifest.version <= installed:
        raise UpdateRejected(f"version {manifest.version} is not newer than installed {installed}")
    if installed < manifest.min_version:
        raise UpdateRejected(
            f"installed {installed} is older than the required minimum {manifest.min_version}"
        )


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _installed_version(root: Path) -> Version | None:
    text = link_version(root, "current")
    if text is None:
        return None
    try:
        return Version.parse(text)
    except ManifestError as error:
        raise UpdateRejected(f"installed version is unreadable: {text!r}") from error


def apply_bundle(
    bundle: Path,
    *,
    keys_dir: Path,
    target: Target,
    root: Path = DEFAULT_ROOT,
    runner: CommandRunner = run_command,
    python: str = sys.executable,
    self_check: Sequence[str] = SELF_CHECK_ARGS,
    priority: Sequence[str] = LOW_PRIORITY,
    expected_name: str = APPLICATION_NAME,
    max_bytes: int = MAX_BUNDLE_BYTES,
    free_bytes: Callable[[Path], int] = _free_bytes,
    sync: Callable[[], None] = os.sync,
) -> ApplyResult:
    """Verify ``bundle`` and install it; raises :class:`UpdateRejected` or :class:`UpdateFailed`."""
    root.mkdir(parents=True, exist_ok=True)
    staging_root = root / STAGING_DIR
    shutil.rmtree(staging_root, ignore_errors=True)
    staging_root.mkdir()
    staging = Path(tempfile.mkdtemp(dir=staging_root))
    try:
        manifest, key_id = _check_bundle(
            bundle, staging, keys_dir, target, root, runner, expected_name, max_bytes, free_bytes
        )
        return _install(manifest, key_id, staging, root, runner, python, self_check, priority, sync)
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def _check_bundle(
    bundle: Path,
    staging: Path,
    keys_dir: Path,
    target: Target,
    root: Path,
    runner: CommandRunner,
    expected_name: str,
    max_bytes: int,
    free_bytes: Callable[[Path], int],
) -> tuple[Manifest, str]:
    """Run every check and leave the verified wheels in ``staging``."""
    try:
        with BundleReader.open(bundle, max_bytes=max_bytes) as reader:
            manifest_bytes, signature = reader.read_signed_part()
            key_id = verify_with_keys(manifest_bytes, signature, keys_dir, runner=runner)
            manifest = parse_manifest(manifest_bytes)
            check_manifest(
                manifest,
                signing_key_id=key_id,
                target=target,
                installed=_installed_version(root),
                expected_name=expected_name,
            )
            needed = required_free_bytes(manifest)
            if free_bytes(root) < needed:
                raise UpdateRejected(f"not enough free space: {needed} bytes needed")
            reader.read_payload(manifest, staging)
    except (BundleError, ManifestError, OSError) as error:
        raise UpdateRejected(str(error)) from error
    (staging / MANIFEST_FILE).write_bytes(manifest_bytes)
    # The image verifies the system files again at every boot (ADR 0022).
    (staging / SIGNATURE_FILE).write_bytes(signature)
    return manifest, key_id


def _run(
    runner: CommandRunner, priority: Sequence[str], args: Sequence[str], timeout_s: float, what: str
) -> None:
    result = runner([*priority, *args], timeout_s)
    if result.returncode != 0:
        raise UpdateFailed(f"{what} failed: {result.tail()}")


def _install(
    manifest: Manifest,
    key_id: str,
    staging: Path,
    root: Path,
    runner: CommandRunner,
    python: str,
    self_check: Sequence[str],
    priority: Sequence[str],
    sync: Callable[[], None],
) -> ApplyResult:
    version = manifest.version.text
    target_dir = release_dir(root, version)
    (root / RELEASES_DIR).mkdir(exist_ok=True)
    # Unfinished releases, and a leftover of this very version (for example one that
    # was rolled back), are never current or previous: current is older than this one.
    prune_releases(root)
    try:
        venv = target_dir / "venv"
        _run(runner, priority, [python, *VENV_ARGS, str(venv)], VENV_TIMEOUT_S, "venv creation")
        venv_python = str(venv / "bin" / "python")
        wheels = [str(staging / item.name) for item in manifest.files]
        _run(
            runner,
            priority,
            [
                venv_python, "-m", "pip", "install", "--no-index", "--no-deps",
                # Exactly the listed wheels, even if the system has the same version.
                "--ignore-installed", "--disable-pip-version-check", "--no-input", *wheels,
            ],
            PIP_TIMEOUT_S,
            "wheel installation",
        )  # fmt: skip
        _run(
            runner,
            priority,
            [venv_python, *self_check],
            SELF_CHECK_TIMEOUT_S,
            "self-check",
        )
        shutil.copyfile(staging / MANIFEST_FILE, target_dir / MANIFEST_FILE)
        shutil.copyfile(staging / SIGNATURE_FILE, target_dir / SIGNATURE_FILE)
        if manifest.system:
            shutil.copytree(
                staging / SYSTEM_DIR, target_dir / SYSTEM_DIR, copy_function=shutil.copyfile
            )
        sync()  # the environment must be on disk before COMPLETE is
        atomic_write(target_dir / COMPLETE_MARKER, f"{version}\n".encode("ascii"))
        fsync_directory(target_dir)
        fsync_directory(root / RELEASES_DIR)
    except BaseException:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise
    return _switch(root, version, key_id)


def _switch(root: Path, version: str, key_id: str) -> ApplyResult:
    old = link_version(root, "current")
    if old is None:
        # First installation: nothing to fall back to, so no trial.
        write_state(root, UpdateState(version=version))
        switch_link(root, "current", version)
        return ApplyResult(version, None, key_id, trial=False)
    switch_link(root, "previous", old)
    # State before the switch: a crash in between leaves a harmless trial of the old
    # release instead of an untracked new one.
    write_state(root, begin_trial(version, old))
    switch_link(root, "current", version)
    prune_releases(root)
    return ApplyResult(version, old, key_id, trial=True)
