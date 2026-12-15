# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The web server and its host: bind, stop, rebind, retry, and refuse unsafe addresses."""

from __future__ import annotations

import http.client
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from flask import Flask

from setup_ui_helpers import make_env
from track_id_printer.settings import SettingsStore
from track_id_printer.setup_ui import BindError, FakeHooks, WebHost, WebServer, create_app
from track_id_printer.setup_ui.web_host import Server

WAIT_S = 5.0


def wait_until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)


def status_of(host: str, port: int) -> int:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request("GET", "/")
        return connection.getresponse().status
    finally:
        connection.close()


# --- WebServer (real waitress on loopback) -------------------------------------------------


def test_web_server_serves_and_stops(tmp_path: Path) -> None:
    app = make_env(tmp_path).app
    server = WebServer(app, port=0)
    server.start()
    port = server.port
    try:
        assert status_of("127.0.0.1", port) == 302
    finally:
        server.stop()
    with pytest.raises(OSError):  # connection refused
        status_of("127.0.0.1", port)
    server.stop()  # a second stop is harmless


def test_web_server_releases_the_port_when_stopped(tmp_path: Path) -> None:
    app = make_env(tmp_path).app
    first = WebServer(app, port=0)
    first.start()
    port = first.port
    first.stop()
    second = WebServer(app, port=port)  # the very same port, at once
    second.start()
    try:
        assert second.port == port
        assert status_of("127.0.0.1", port) == 302
    finally:
        second.stop()


def test_web_server_refuses_wildcard_and_link_local_hosts(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "s.json", assets_dir=tmp_path / "assets")
    for host in ("0.0.0.0", "::", "169.254.1.2", "localhost"):  # noqa: S104
        with pytest.raises(BindError):
            create_app(store, assets_dir=store.assets_dir, hooks=FakeHooks(), host=host)


def test_web_server_start_twice_is_an_error(tmp_path: Path) -> None:
    server = WebServer(make_env(tmp_path).app, port=0)
    server.start()
    try:
        with pytest.raises(RuntimeError, match="already"):
            server.start()
    finally:
        server.stop()


def test_web_server_port_needs_a_start(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="not started"):
        _ = WebServer(make_env(tmp_path).app, port=0).port


# --- WebHost with a fake server ------------------------------------------------------------


class FakeServer:
    """Records its life; ``start`` can fail while ``fail`` is set."""

    def __init__(self, host: str, log: list[str], fail: threading.Event, port: int) -> None:
        self.host = host
        self._log = log
        self._fail = fail
        self.port = port

    def start(self) -> None:
        if self._fail.is_set():
            self._log.append(f"fail {self.host}")
            raise OSError("address not available")
        self._log.append(f"start {self.host}")

    def stop(self) -> None:
        self._log.append(f"stop {self.host}")


class Rig:
    def __init__(self, server_port: int = 8080) -> None:
        self.server_port = server_port
        self.log: list[str] = []
        self.fail = threading.Event()
        self.created: list[str] = []
        self.host = WebHost(self._app, server_factory=self._server, retry_interval_s=0.02)

    def _app(self, host: str) -> Flask:
        self.created.append(host)
        app = Flask(__name__)
        app.config["SETUP_UI_HOST"] = host
        return app

    def _server(self, app: Flask, port: int) -> Server:
        return FakeServer(str(app.config["SETUP_UI_HOST"]), self.log, self.fail, self.server_port)


@pytest.fixture
def rig() -> Iterator[Rig]:
    made = Rig()
    yield made
    made.host.close()


def test_nothing_runs_until_an_address_is_set(rig: Rig) -> None:
    time.sleep(0.05)
    assert rig.log == []
    assert rig.host.url is None


def test_address_start_change_and_stop(rig: Rig) -> None:
    rig.host.set_address("192.0.2.5")
    wait_until(lambda: rig.host.bound == "192.0.2.5", "the first bind")
    assert rig.host.url == "http://192.0.2.5:8080/"
    rig.host.set_address("192.0.2.9")
    wait_until(lambda: rig.host.bound == "192.0.2.9", "the rebind")
    rig.host.set_address(None)
    wait_until(lambda: rig.host.bound is None, "the stop")
    assert rig.log == ["start 192.0.2.5", "stop 192.0.2.5", "start 192.0.2.9", "stop 192.0.2.9"]
    assert rig.host.url is None


def test_same_address_again_does_nothing(rig: Rig) -> None:
    rig.host.set_address("192.0.2.5")
    wait_until(lambda: rig.host.bound == "192.0.2.5", "the bind")
    rig.host.set_address("192.0.2.5")
    time.sleep(0.05)
    assert rig.log == ["start 192.0.2.5"]


def test_failed_bind_is_retried_until_it_works(rig: Rig) -> None:
    rig.fail.set()
    rig.host.set_address("192.0.2.5")
    wait_until(lambda: rig.log.count("fail 192.0.2.5") >= 2, "retries")
    assert rig.host.bound is None
    rig.fail.clear()
    wait_until(lambda: rig.host.bound == "192.0.2.5", "the successful retry")


def test_a_new_address_ends_the_retry_wait(rig: Rig) -> None:
    rig.fail.set()
    rig.host.set_address("192.0.2.5")
    wait_until(lambda: "fail 192.0.2.5" in rig.log, "the first failure")
    rig.fail.clear()
    rig.host.set_address("192.0.2.6")
    wait_until(lambda: rig.host.bound == "192.0.2.6", "the bind to the new address")


def test_url_omits_port_80() -> None:
    made = Rig(server_port=80)
    try:
        made.host.set_address("192.0.2.5")
        wait_until(lambda: made.host.url is not None, "the bind")
        assert made.host.url == "http://192.0.2.5/"
    finally:
        made.host.close()


def test_close_stops_the_running_server(rig: Rig) -> None:
    rig.host.set_address("192.0.2.5")
    wait_until(lambda: rig.host.bound == "192.0.2.5", "the bind")
    rig.host.close()
    assert rig.log == ["start 192.0.2.5", "stop 192.0.2.5"]


def test_an_unsafe_address_is_never_served(tmp_path: Path) -> None:
    """With the real app factory, link-local and wildcard addresses fail in create_app."""
    env = make_env(tmp_path)
    started: list[str] = []

    def factory(host: str) -> Flask:
        return create_app(env.store, assets_dir=env.store.assets_dir, hooks=env.hooks, host=host)

    class Spy:
        port = 0

        def start(self) -> None:
            started.append("start")

        def stop(self) -> None:
            pass

    host = WebHost(factory, server_factory=lambda app, port: Spy(), retry_interval_s=0.02)
    try:
        for address in ("169.254.3.4", "0.0.0.0", "::"):  # noqa: S104
            host.set_address(address)
            time.sleep(0.1)
            assert host.bound is None
        assert started == []
    finally:
        host.close()


def test_waitress_limits_bound_what_an_anonymous_client_can_buffer(tmp_path: Path) -> None:
    app = make_env(tmp_path).app
    server = WebServer(app, port=0)
    server.start()
    try:
        adjustments = server._server.adj
        assert adjustments.connection_limit <= 6
        assert adjustments.channel_timeout <= 30
        assert adjustments.max_request_header_size <= 16 * 1024
        assert adjustments.max_request_body_size == app.config["MAX_CONTENT_LENGTH"]
    finally:
        server.stop()
