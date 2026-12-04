# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared fixtures for the web interface tests: app, client, clock, login."""

# ruff: noqa: S105

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from flask import Flask
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from track_id_printer.settings import (
    NetworkSettings,
    Settings,
    SettingsStore,
    SystemSettings,
    hash_password,
    provision_first_start,
)
from track_id_printer.setup_ui import FakeHooks, create_app

PASSWORD = "correct horse battery"
_TOKEN = re.compile(r'name="csrf_token" value="([^"]+)"')


class FakeClock:
    """Seconds that only move when a test says so."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class Env:
    """An app with everything a test needs to poke at it."""

    app: Flask
    client: FlaskClient
    store: SettingsStore
    hooks: FakeHooks
    clock: FakeClock
    path: Path

    def settings(self) -> Settings:
        return self.store.load().settings

    def token(self, path: str = "/login") -> str:
        """Fetch a page and return its CSRF token."""
        return page_token(self.client.get(path, follow_redirects=True))

    def post(self, path: str, data: dict[str, str] | None = None, **kwargs: object) -> TestResponse:
        """POST with a valid CSRF token taken from ``token_from``."""
        token_from = str(kwargs.pop("token_from", "/login"))
        payload = {"csrf_token": self.token(token_from), **(data or {})}
        return self.client.post(path, data=payload, **kwargs)

    def login(self, password: str = PASSWORD) -> TestResponse:
        return self.post("/login", {"password": password})


def page_token(response: TestResponse) -> str:
    match = _TOKEN.search(response.get_data(as_text=True))
    assert match, "no CSRF token on the page"
    return match.group(1)


def configured_settings() -> Settings:
    base = Settings()
    network = replace(base.network, wifi_country="DE")
    system = SystemSettings(admin_password_hash=hash_password(PASSWORD, n=2**10))
    return provision_first_start(replace(base, network=network, system=system))


def make_env(tmp_path: Path, *, configured: bool = True, settings: Settings | None = None) -> Env:
    path = tmp_path / "settings.json"
    store = SettingsStore(path, assets_dir=tmp_path / "assets")
    if configured:
        store.save(settings or configured_settings())
    hooks = FakeHooks(version="1.2.3")
    clock = FakeClock()
    app = create_app(store, assets_dir=store.assets_dir, hooks=hooks, clock=clock)
    return Env(app, app.test_client(), store, hooks, clock, path)


def make_logged_in(tmp_path: Path, settings: Settings | None = None) -> Env:
    env = make_env(tmp_path, settings=settings)
    assert env.login().status_code == 302
    env.hooks.calls.clear()
    return env


def with_network(settings: Settings, **changes: object) -> Settings:
    return replace(settings, network=replace(settings.network, **changes))  # type: ignore[arg-type]


__all__ = [
    "PASSWORD",
    "Env",
    "FakeClock",
    "NetworkSettings",
    "configured_settings",
    "make_env",
    "make_logged_in",
    "page_token",
    "with_network",
]
