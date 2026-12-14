# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Root actions through systemd: command lines, the remount pairing and the store hooks."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from track_id_printer.privileged import (
    DataPartition,
    PrivilegedActionError,
    PrivilegedActions,
    action_unit,
    is_host_label,
)
from track_id_printer.service import DeviceService, ServiceOptions
from track_id_printer.settings import Settings, SettingsStore
from track_id_printer.update.commands import CommandResult


class Recorder:
    """A command runner that records what ran and can fail one action."""

    def __init__(self, *, fail: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail

    def __call__(self, args: Sequence[str], timeout_s: float) -> CommandResult:
        assert timeout_s > 0
        self.calls.append(list(args))
        if self.fail is not None and self.fail in args[-1]:
            return CommandResult(1, stderr="boom")
        return CommandResult(0)

    @property
    def units(self) -> list[str]:
        return [call[-1] for call in self.calls]


def test_data_rw_command_is_exact() -> None:
    runner = Recorder()
    PrivilegedActions(runner).run("data-rw")
    assert runner.calls == [
        ["systemctl", "start", "--no-ask-password", "--wait", "tip-action@data-rw.service"]
    ]


def test_reboot_does_not_wait() -> None:
    runner = Recorder()
    PrivilegedActions(runner).reboot()
    assert runner.calls == [
        ["systemctl", "start", "--no-ask-password", "--no-block", "tip-action@reboot.service"]
    ]


def test_hostname_command() -> None:
    runner = Recorder()
    PrivilegedActions(runner).set_hostname("my-box")
    assert runner.units == ["tip-action@hostname-my-box.service"]


def test_clock_command_uses_whole_seconds() -> None:
    runner = Recorder()
    PrivilegedActions(runner).set_clock(datetime(2026, 12, 14, 21, 0, 5, 900_000, tzinfo=UTC))
    assert runner.units == ["tip-action@clock-1797282005.service"]


def test_clock_command_needs_a_time_zone() -> None:
    runner = Recorder()
    with pytest.raises(ValueError, match="time zone"):
        PrivilegedActions(runner).set_clock(datetime(2026, 12, 14, 21, 0))
    assert runner.calls == []


def test_the_service_sets_the_clock_through_the_privileged_action(tmp_path: Path) -> None:
    runner = Recorder()
    service = DeviceService(
        ServiceOptions(settings_path=tmp_path / "settings.json", fake_hardware=True),
        privileged=PrivilegedActions(runner),
    )
    service._set_system_clock(datetime(2026, 12, 14, 21, 0, 5, tzinfo=UTC))
    assert runner.units == ["tip-action@clock-1797282005.service"]


@pytest.mark.parametrize(
    "action",
    ["", "rtc-load", "clock-1", "clock-now", "data-rw ", "hostname-",
     "hostname-Upper", "hostname--a", "hostname-a_b",
     "hostname-" + "a" * 64, "hostname-a b", "reboot-now", "../data-rw"],
)  # fmt: skip
def test_unknown_or_malformed_actions_are_refused(action: str) -> None:
    runner = Recorder()
    with pytest.raises(ValueError, match="not a privileged action"):
        PrivilegedActions(runner).run(action)
    assert runner.calls == []


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        ("a", True),
        ("track-id-printer", True),
        ("0abc9", True),
        ("a" * 63, True),
        ("a" * 64, False),
        ("", False),
        ("-a", False),
        ("a-", False),
        ("A", False),
        ("a.b", False),
        ("a_b", False),
        ("ä", False),
        ("a\n", False),
    ],
)
def test_host_label_validation(name: str, valid: bool) -> None:
    assert is_host_label(name) is valid
    if valid:
        assert action_unit(f"hostname-{name}") == f"tip-action@hostname-{name}.service"


def test_failed_action_raises_with_the_output() -> None:
    with pytest.raises(PrivilegedActionError, match="data-rw failed: boom"):
        PrivilegedActions(Recorder(fail="data-rw")).run("data-rw")


def test_remount_pairs_and_nests() -> None:
    runner = Recorder()
    partition = DataPartition(PrivilegedActions(runner))
    with partition.writable():
        with partition.writable():
            pass
        assert runner.units == ["tip-action@data-rw.service"]
    assert runner.units == ["tip-action@data-rw.service", "tip-action@data-ro.service"]


def test_failed_remount_rw_raises_and_leaves_no_writer() -> None:
    runner = Recorder(fail="data-rw")
    partition = DataPartition(PrivilegedActions(runner))
    with pytest.raises(PrivilegedActionError):
        partition.before_write()
    partition.after_write()  # nothing to undo
    assert runner.units == ["tip-action@data-rw.service"]


def test_failed_remount_ro_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    runner = Recorder(fail="data-ro")
    partition = DataPartition(PrivilegedActions(runner))
    with partition.writable():
        pass
    assert "cannot remount" in caplog.text


def test_concurrent_writers_remount_once() -> None:
    runner = Recorder()
    partition = DataPartition(PrivilegedActions(runner))
    inside = threading.Barrier(3)

    def write() -> None:
        with partition.writable():
            inside.wait(timeout=5)

    threads = [threading.Thread(target=write) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert runner.units == ["tip-action@data-rw.service", "tip-action@data-ro.service"]


def test_settings_store_save_is_wrapped(tmp_path: Path) -> None:
    runner = Recorder()
    service = DeviceService(
        ServiceOptions(settings_path=tmp_path / "s" / "settings.json", remount_data=True),
        privileged=PrivilegedActions(runner),
    )
    service.store.save(Settings())
    service.store.write_assets({"logo.png": b"x"})
    assert runner.units == ["tip-action@data-rw.service", "tip-action@data-ro.service"] * 2
    assert (tmp_path / "s" / "settings.json").is_file()


def test_no_remount_without_the_flag(tmp_path: Path) -> None:
    runner = Recorder()
    service = DeviceService(
        ServiceOptions(settings_path=tmp_path / "settings.json"),
        privileged=PrivilegedActions(runner),
    )
    service.store.save(Settings())
    assert runner.calls == []


def test_erase_removes_settings_and_assets_inside_one_window(tmp_path: Path) -> None:
    events: list[str] = []
    store = SettingsStore(
        tmp_path / "settings.json",
        assets_dir=tmp_path / "assets",
        before_write=lambda: events.append("rw"),
        after_write=lambda: events.append("ro"),
    )
    store.save(Settings())
    store.write_assets({"logo.png": b"x", "font.ttf": b"y"})
    events.clear()
    store.erase()
    assert not store.path.exists()
    assert list(store.assets_dir.iterdir()) == []
    assert events == ["rw", "ro"]


def test_erase_without_anything_to_delete(tmp_path: Path) -> None:
    SettingsStore(tmp_path / "missing" / "settings.json").erase()


def test_erase_closes_the_window_when_deleting_fails(tmp_path: Path) -> None:
    events: list[str] = []
    store = SettingsStore(
        tmp_path / "settings.json",
        assets_dir=tmp_path / "assets",
        before_write=lambda: events.append("rw"),
        after_write=lambda: events.append("ro"),
    )
    store.path.mkdir()  # a directory cannot be unlinked as a file
    (store.path / "x").write_text("x")
    with pytest.raises(OSError):  # the exact errno differs per platform
        store.erase()
    assert events == ["rw", "ro"]
