# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""JSON file storage on the settings partition (ADR 0008).

The partition is read-only in normal operation. :class:`SettingsStore` calls
``before_write`` before it writes (the device remounts read-write there) and
``after_write`` afterwards, also if writing failed. Every file is written to a
temporary file in the same directory, flushed, ``fsync``-ed, renamed over the
old one, and the directory is ``fsync``-ed, so power loss leaves either the
old or the new file.
"""

from __future__ import annotations

import enum
import json
import os
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from track_id_printer.settings.migrations import MigrationError, migrate_document
from track_id_printer.settings.schema import (
    SCHEMA_VERSION,
    Settings,
    SettingsValidationError,
    decode_settings,
    ensure_valid,
    settings_to_dict,
)

MAX_SETTINGS_BYTES: Final = 1024 * 1024
"""A larger settings file is treated as corrupt."""


class LoadStatus(enum.Enum):
    """Outcome of :meth:`SettingsStore.load`."""

    LOADED = "loaded"
    MIGRATED = "migrated"
    """Loaded from an older schema version; the file on disk is unchanged."""
    DEFAULTS_NO_FILE = "defaults_no_file"
    DEFAULTS_INVALID = "defaults_invalid"
    """File unreadable or invalid; defaults are used and the file is left alone."""


@dataclass(frozen=True, slots=True)
class LoadResult:
    """The settings to use and what happened while loading them."""

    settings: Settings
    status: LoadStatus
    problems: tuple[str, ...] = ()


def settings_document(settings: Settings) -> dict[str, object]:
    """Build the on-disk document including passwords."""
    return {
        "schema_version": SCHEMA_VERSION,
        "settings": settings_to_dict(settings, include_secrets=True),
    }


class SettingsStore:
    """Reads and writes the settings file and the assets directory."""

    def __init__(
        self,
        path: Path,
        *,
        assets_dir: Path | None = None,
        before_write: Callable[[], None] | None = None,
        after_write: Callable[[], None] | None = None,
    ) -> None:
        """Create a store; ``assets_dir`` defaults to ``assets`` next to the file."""
        self.path = path
        self.assets_dir = assets_dir if assets_dir is not None else path.parent / "assets"
        self._before_write = before_write
        self._after_write = after_write

    def load(self) -> LoadResult:
        """Load the settings; never raises. Problems are reported in the result."""
        try:
            with self.path.open("rb") as handle:
                raw = handle.read(MAX_SETTINGS_BYTES + 1)
        except FileNotFoundError:
            return LoadResult(Settings(), LoadStatus.DEFAULTS_NO_FILE)
        except OSError as error:
            return self._invalid(f"cannot read {self.path}: {error}")
        if len(raw) > MAX_SETTINGS_BYTES:
            return self._invalid(f"{self.path} is larger than {MAX_SETTINGS_BYTES} bytes")
        try:
            parsed = json.loads(raw.decode("utf-8"))
            migrated = isinstance(parsed, dict) and parsed.get("schema_version") != SCHEMA_VERSION
            document = migrate_document(parsed)
            settings, _ = decode_settings(document.get("settings", {}))
        except (ValueError, RecursionError) as error:
            # JSON and Unicode errors are ValueErrors, as are migration and validation errors.
            if isinstance(error, SettingsValidationError):
                return LoadResult(
                    Settings(),
                    LoadStatus.DEFAULTS_INVALID,
                    tuple(str(issue) for issue in error.issues),
                )
            kind = "invalid" if isinstance(error, MigrationError) else "unreadable"
            return self._invalid(f"{self.path} is {kind}: {error}")
        return LoadResult(settings, LoadStatus.MIGRATED if migrated else LoadStatus.LOADED)

    @staticmethod
    def _invalid(problem: str) -> LoadResult:
        return LoadResult(Settings(), LoadStatus.DEFAULTS_INVALID, (problem,))

    def save(self, settings: Settings) -> None:
        """Validate and write the settings atomically.

        Raises :class:`SettingsValidationError` before touching the disk if the
        settings are invalid, and :class:`OSError` if writing fails (the old
        file stays in place).
        """
        ensure_valid(settings)
        data = json.dumps(settings_document(settings), indent=2, ensure_ascii=False).encode()
        self._write([(self.path, data)])

    def write_assets(self, assets: Mapping[str, bytes]) -> None:
        """Write asset files (logo, fonts) atomically, one by one, in one write window."""
        self._write([(self.assets_dir / name, data) for name, data in assets.items()])

    def remove_assets(self, names: Iterable[str]) -> None:
        """Delete asset files that no profile refers to any more, in one write window.

        Names must be plain file names; a missing file is not an error.
        """
        wanted = [self.assets_dir / name for name in names]
        if any(path.parent != self.assets_dir for path in wanted):
            raise ValueError("asset names must be plain file names")
        if not wanted:
            return
        if self._before_write is not None:
            self._before_write()
        try:
            for path in wanted:
                path.unlink(missing_ok=True)
            if self.assets_dir.is_dir():
                _fsync_directory(self.assets_dir)
        finally:
            if self._after_write is not None:
                self._after_write()

    def erase(self) -> None:
        """Delete the settings file and every asset in one write window (factory reset).

        Missing files are fine. Raises :class:`OSError` if a file cannot be removed.
        """
        if self._before_write is not None:
            self._before_write()
        try:
            self.path.unlink(missing_ok=True)
            _fsync_directory_if_exists(self.path.parent)
            if self.assets_dir.is_dir():
                for entry in self.assets_dir.iterdir():
                    if entry.is_file() or entry.is_symlink():
                        entry.unlink()
                _fsync_directory_if_exists(self.assets_dir)
        finally:
            if self._after_write is not None:
                self._after_write()

    def _write(self, files: list[tuple[Path, bytes]]) -> None:
        """Run the hooks around atomic writes."""
        if self._before_write is not None:
            self._before_write()
        try:
            for path, data in files:
                atomic_write(path, data)
        finally:
            if self._after_write is not None:
                self._after_write()


def atomic_write(path: Path, data: bytes) -> None:
    """Replace ``path`` by ``data`` so that a crash leaves the old or the new content."""
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    _fsync_directory(directory)


def _fsync_directory_if_exists(directory: Path) -> None:
    if directory.is_dir():
        _fsync_directory(directory)


def _fsync_directory(directory: Path) -> None:
    """Make the rename durable."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
