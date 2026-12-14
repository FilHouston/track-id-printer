# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the device log download."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from setup_ui_helpers import Env, make_env, make_logged_in
from track_id_printer.setup_ui import FakeHooks, create_app, views_log
from track_id_printer.update.commands import CommandResult


class FakeJournal:
    def __init__(self, result: CommandResult | None = None) -> None:
        self.result = result or CommandResult(0, stdout="2026-12-14T10:00:00 tip: hello\n")
        self.calls: list[tuple[list[str], float]] = []

    def __call__(self, args: Sequence[str], timeout_s: float) -> CommandResult:
        self.calls.append((list(args), timeout_s))
        return self.result


def logged_in_with(tmp_path: Path, journal: FakeJournal) -> Env:
    env = make_env(tmp_path)
    app = create_app(
        env.store,
        assets_dir=env.store.assets_dir,
        hooks=FakeHooks(version="1"),
        log_runner=journal,
    )
    env.app = app
    env.client = app.test_client()
    assert env.login().status_code == 302
    return env


def test_log_is_an_attachment_with_the_selected_units(tmp_path: Path) -> None:
    journal = FakeJournal()
    env = logged_in_with(tmp_path, journal)
    response = env.client.get("/log/current.txt")
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert "attachment" in response.headers["Content-Disposition"]
    assert "track-id-printer-log.txt" in response.headers["Content-Disposition"]
    assert "tip: hello" in response.get_data(as_text=True)
    args, timeout = journal.calls[0]
    assert args[0] == "journalctl"
    assert "--no-pager" in args
    assert "--boot=0" in args
    assert "track-id-printer.service" in args
    assert "NetworkManager.service" in args
    assert timeout > 0
    assert "-k" in journal.calls[1][0]


@pytest.fixture(autouse=True)
def no_saved_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(views_log, "PREVIOUS_START_FILE", tmp_path / "none" / "previous-start.txt")


def test_previous_boot_is_selected(tmp_path: Path) -> None:
    journal = FakeJournal()
    env = logged_in_with(tmp_path, journal)
    response = env.client.get("/log/previous.txt")
    assert "previous-boot" in response.headers["Content-Disposition"]
    assert "--boot=-1" in journal.calls[0][0]


def test_unknown_log_is_404(tmp_path: Path) -> None:
    env = logged_in_with(tmp_path, FakeJournal())
    assert env.client.get("/log/other.txt").status_code == 404


def test_failure_is_described_in_the_text(tmp_path: Path) -> None:
    journal = FakeJournal(CommandResult(-1, stderr="journalctl timed out after 20 s"))
    env = logged_in_with(tmp_path, journal)
    response = env.client.get("/log/current.txt")
    assert response.status_code == 200
    assert "could not be read: journalctl timed out" in response.get_data(as_text=True)


def test_log_needs_a_login_and_the_first_run(tmp_path: Path) -> None:
    configured = make_env(tmp_path / "a")
    response = configured.client.get("/log/current.txt")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    fresh = make_env(tmp_path / "b", configured=False)
    response = fresh.client.get("/log/current.txt")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/first-run")


def test_status_and_system_pages_link_the_log(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for path in ("/status", "/system"):
        page = env.client.get(path).get_data(as_text=True)
        assert 'href="/log/current.txt"' in page
        assert 'href="/log/previous.txt"' in page


def test_previous_start_prefers_the_saved_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = tmp_path / "previous-start.txt"
    saved.write_text("saved at shutdown\nlast line", encoding="utf-8")
    monkeypatch.setattr(views_log, "PREVIOUS_START_FILE", saved)
    journal = FakeJournal()
    env = logged_in_with(tmp_path, journal)
    response = env.client.get("/log/previous.txt")
    assert response.get_data(as_text=True) == "saved at shutdown\nlast line\n"
    assert "previous-boot" in response.headers["Content-Disposition"]
    assert journal.calls == []
    # the current start is never taken from the file
    assert "tip: hello" in env.client.get("/log/current.txt").get_data(as_text=True)


def test_previous_start_falls_back_to_the_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = tmp_path / "previous-start.txt"
    saved.write_text("  \n", encoding="utf-8")
    monkeypatch.setattr(views_log, "PREVIOUS_START_FILE", saved)
    journal = FakeJournal()
    env = logged_in_with(tmp_path, journal)
    assert "tip: hello" in env.client.get("/log/previous.txt").get_data(as_text=True)
    assert "--boot=-1" in journal.calls[0][0]


def test_saved_log_is_read_bounded(tmp_path: Path) -> None:
    saved = tmp_path / "previous-start.txt"
    saved.write_bytes(b"x" * (views_log.MAX_SAVED_LOG_BYTES + 100) + b"end\n")
    text = views_log.read_saved_log(saved)
    assert text is not None
    assert len(text) == views_log.MAX_SAVED_LOG_BYTES
    assert text.endswith("end\n")
    assert views_log.read_saved_log(tmp_path / "missing") is None
