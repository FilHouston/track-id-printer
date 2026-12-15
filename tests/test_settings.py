# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the settings package: schema, passwords, storage, migration, transfer, conversion."""

# ruff: noqa: S105, S106

from __future__ import annotations

import base64
import json
import re
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from track_id_printer.controller import DEFAULT_COOLDOWN_S
from track_id_printer.selection import SelectionSettings
from track_id_printer.settings import (
    SCHEMA_VERSION,
    BehaviourSettings,
    LoadStatus,
    MigrationError,
    NetworkSettings,
    PrinterSettings,
    PrinterTransport,
    ReceiptProfile,
    ReceiptSettings,
    Settings,
    SettingsStore,
    SettingsValidationError,
    SystemSettings,
    TracklistSettings,
    TransferError,
    WifiNetwork,
    commit_import,
    decode_settings,
    export_settings,
    generate_access_point_password,
    hash_password,
    import_json,
    import_settings,
    load_logo,
    migrate_document,
    provision_first_start,
    settings_to_dict,
    to_cooldown_s,
    to_receipt_layout,
    to_selection_settings,
    validate_settings,
    verify_password,
)
from track_id_printer.settings.passwords import AP_PASSWORD_ALPHABET
from track_id_printer.settings.storage import atomic_write
from track_id_printer.ticket import (
    PAPER_80MM_DOTS,
    LogoMode,
    QrMode,
    QrSize,
    ReceiptLayout,
    TrackField,
)

FAST_SCRYPT = {"n": 2**10}
GOOD_PASSWORD = "correct horse battery"


def paths(settings: Settings) -> set[str]:
    return {issue.path for issue in validate_settings(settings)}


def png_bytes(size: tuple[int, int] = (20, 10)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (0, 0, 0)).save(buffer, format="PNG")
    return buffer.getvalue()


def sample_settings() -> Settings:
    profile = ReceiptProfile(
        name="Late night",
        logo_file="logo.png",
        header_text="Hello {event}",
        event_name="Night",
        track_fields=frozenset({TrackField.BPM, TrackField.KEY}),
        qr_mode=QrMode.TEMPLATE,
        qr_url="https://example.org/?q={artist}+{title}",
        qr_size=QrSize.LARGE,
    )
    return Settings(
        receipt=ReceiptSettings(
            profiles=(ReceiptProfile(), profile),
            active_profile="Late night",
        ),
        behaviour=BehaviourSettings(cooldown_s=30, max_tracks=1),
        tracklist=TracklistSettings(enabled=True, length=5),
        printer=PrinterSettings(paper_width_mm=80, heating_time=100, heating_dots=7),
        network=NetworkSettings(
            wifi=(
                WifiNetwork("Home", "homepassword", 5),
                WifiNetwork("Studio", "", 1),
            ),
            wifi_country="DE",
            ap_name="my-printer",
            ap_password="abcdefghjkmn",
            host_name="printer1",
        ),
        system=SystemSettings(
            admin_password_hash=hash_password(GOOD_PASSWORD, **FAST_SCRYPT),
            time_zone="Europe/Berlin",
        ),
    )


# --- defaults -------------------------------------------------------------


def test_defaults_match_catalogue() -> None:
    s = Settings()
    profile = s.receipt.active
    assert len(s.receipt.profiles) == 1
    assert profile.logo_file is None
    assert profile.header_text == profile.footer_text == profile.event_name == ""
    assert profile.track_fields == frozenset()
    assert profile.master_mark is True
    assert (profile.date_format, profile.clock_24h, profile.language) == ("%Y-%m-%d", True, "en")
    assert profile.qr_mode is QrMode.OFF
    assert profile.qr_size is QrSize.MEDIUM
    assert profile.qr_show_url is True
    assert s.behaviour == BehaviourSettings(10, 2, 10, 90, 4, 80, s.behaviour.led_breathing)
    assert s.behaviour.led_breathing.value == "normal"
    assert s.tracklist == TracklistSettings(enabled=False, length=10)
    assert s.printer.transport is PrinterTransport.BLUETOOTH
    assert (s.printer.bluetooth_address, s.printer.bluetooth_channel) == ("", 1)
    assert s.printer.paper_width_mm == 58
    assert s.printer.paper_width_dots == 384
    assert (s.printer.heating_time, s.printer.heating_dots) == (None, None)
    assert (s.printer.serial_speed_baud, s.printer.feed_lines) == (9600, 4)
    assert s.printer.cutter is False
    assert s.printer.paper_out_indication is True
    assert s.network.wifi == ()
    assert s.network.wifi_country is None
    assert s.network.ap_name == "track-id-printer-XXXX"
    assert s.network.ap_password == ""
    assert s.network.ap_window_min == 15
    assert s.network.host_name == "track-id-printer"
    assert s.system.admin_password_hash is None
    assert s.system.time_zone == "UTC"
    assert s.missing_first_use() == ("network.wifi_country", "system.admin_password_hash")
    assert validate_settings(s) == ()


def test_defaults_agree_with_runtime_defaults() -> None:
    s = Settings()
    assert to_selection_settings(s) == SelectionSettings()
    assert to_cooldown_s(s) == DEFAULT_COOLDOWN_S
    layout = to_receipt_layout(s)
    reference = ReceiptLayout()
    assert replace(layout, logo=None) == reference


def test_provision_first_start() -> None:
    s = provision_first_start(Settings())
    assert len(s.network.ap_password) >= 12
    assert set(s.network.ap_password) <= set(AP_PASSWORD_ALPHABET)
    assert re.fullmatch(r"track-id-printer-[a-z0-9]{4}", s.network.ap_name)
    assert validate_settings(s) == ()
    again = provision_first_start(s)
    assert again == s


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "path"),
    [
        (Settings(behaviour=BehaviourSettings(cooldown_s=121)), "behaviour.cooldown_s"),
        (Settings(behaviour=BehaviourSettings(cooldown_s=-1)), "behaviour.cooldown_s"),
        (Settings(behaviour=BehaviourSettings(max_tracks=3)), "behaviour.max_tracks"),
        (
            Settings(behaviour=BehaviourSettings(mid_track_min_percent=95)),
            "behaviour.mid_track_min_percent",
        ),
        (
            Settings(behaviour=BehaviourSettings(rate_limit_per_minute=0)),
            "behaviour.rate_limit_per_minute",
        ),
        (
            Settings(behaviour=BehaviourSettings(led_brightness_percent=5)),
            "behaviour.led_brightness_percent",
        ),
        (Settings(tracklist=TracklistSettings(length=2)), "tracklist.length"),
        (Settings(tracklist=TracklistSettings(length=21)), "tracklist.length"),
        (Settings(printer=PrinterSettings(paper_width_mm=70)), "printer.paper_width_mm"),
        (Settings(printer=PrinterSettings(serial_speed_baud=300)), "printer.serial_speed_baud"),
        (Settings(printer=PrinterSettings(feed_lines=11)), "printer.feed_lines"),
        (Settings(printer=PrinterSettings(heating_time=50)), "printer.heating_time"),
        (
            Settings(printer=PrinterSettings(bluetooth_address="aa:bb:cc:dd:ee:ff")),
            "printer.bluetooth_address",
        ),
        (
            Settings(printer=PrinterSettings(bluetooth_address="AA-BB-CC-DD-EE-FF")),
            "printer.bluetooth_address",
        ),
        (
            Settings(printer=PrinterSettings(bluetooth_address="AA:BB:CC:DD:EE:FF:00")),
            "printer.bluetooth_address",
        ),
        (Settings(printer=PrinterSettings(bluetooth_channel=0)), "printer.bluetooth_channel"),
        (Settings(printer=PrinterSettings(bluetooth_channel=31)), "printer.bluetooth_channel"),
        (Settings(network=NetworkSettings(ap_window_min=4)), "network.ap_window_min"),
        (Settings(network=NetworkSettings(ap_window_min=61)), "network.ap_window_min"),
        (Settings(network=NetworkSettings(ap_password="short")), "network.ap_password"),
        (Settings(network=NetworkSettings(host_name="Bad_Name")), "network.host_name"),
        (Settings(network=NetworkSettings(wifi_country="de")), "network.wifi_country"),
        (Settings(network=NetworkSettings(ap_name="")), "network.ap_name"),
        (Settings(system=SystemSettings(time_zone="Mars/Base")), "system.time_zone"),
        (
            Settings(system=SystemSettings(admin_password_hash="plain")),
            "system.admin_password_hash",
        ),
        (Settings(receipt=ReceiptSettings(active_profile="nope")), "receipt.active_profile"),
        (Settings(receipt=ReceiptSettings(profiles=())), "receipt.profiles"),
    ],
)
def test_validation_names_field(settings: Settings, path: str) -> None:
    assert path in paths(settings)


def test_wifi_errors_use_indexed_paths() -> None:
    wifi = (
        WifiNetwork("ok", "password1", 1),
        WifiNetwork("", "password2", 1),
        WifiNetwork("ok", "short", 500),
        WifiNetwork("x" * 33, "", 0),
    )
    found = paths(Settings(network=NetworkSettings(wifi=wifi)))
    assert {
        "network.wifi[1].ssid",
        "network.wifi[2].ssid",
        "network.wifi[2].password",
        "network.wifi[2].priority",
        "network.wifi[3].ssid",
    } <= found
    assert "network.wifi[0].ssid" not in found


def test_profile_errors() -> None:
    bad = ReceiptProfile(
        name="a",
        logo_file="../evil.png",
        font_file="font.png",
        logo_width_percent=0,
        title_size=2,
        qr_mode=QrMode.TEMPLATE,
        qr_url="https://x.example/{nope}",
        date_format="",
        language="fr",
        header_text="\n" * 20,
    )
    dup = ReceiptProfile(name="a")
    found = paths(Settings(receipt=ReceiptSettings(profiles=(bad, dup), active_profile="a")))
    assert {
        "receipt.profiles[0].logo_file",
        "receipt.profiles[0].font_file",
        "receipt.profiles[0].logo_width_percent",
        "receipt.profiles[0].title_size",
        "receipt.profiles[0].qr_url",
        "receipt.profiles[0].date_format",
        "receipt.profiles[0].language",
        "receipt.profiles[0].header_text",
        "receipt.profiles[1].name",
    } <= found


def test_qr_url_must_be_http() -> None:
    profile = ReceiptProfile(qr_mode=QrMode.FIXED, qr_url="javascript:alert(1)")
    s = Settings(receipt=ReceiptSettings(profiles=(profile,), active_profile=profile.name))
    assert "receipt.profiles[0].qr_url" in paths(s)


def test_error_message_is_precise() -> None:
    issues = validate_settings(Settings(behaviour=BehaviourSettings(cooldown_s=200)))
    assert str(issues[0]) == "behaviour.cooldown_s: must be between 0 and 120, got 200"


def test_decode_reports_all_problems_with_paths() -> None:
    data = {
        "behaviour": {"cooldown_s": "fast", "bogus": 1, "max_tracks": True},
        "network": {"wifi": [{"ssid": "a"}, {"password": "x"}, "text"]},
        "printer": {"paper_width_mm": 58.5},
        "receipt": {"profiles": [{"qr_mode": "huge"}]},
    }
    with pytest.raises(SettingsValidationError) as caught:
        decode_settings(data)
    found = {issue.path for issue in caught.value.issues}
    assert found == {
        "behaviour.cooldown_s",
        "behaviour.bogus",
        "behaviour.max_tracks",
        "network.wifi[1].ssid",
        "network.wifi[2]",
        "printer.paper_width_mm",
        "receipt.profiles[0].qr_mode",
    }


def test_decode_rejects_nan_and_wrong_top_level() -> None:
    with pytest.raises(SettingsValidationError):
        decode_settings([])
    with pytest.raises(SettingsValidationError):
        decode_settings({"tracklist": {"length": float("nan")}})


def test_decode_partial_document_uses_defaults() -> None:
    s, warnings = decode_settings({"behaviour": {"cooldown_s": 20}})
    assert s.behaviour.cooldown_s == 20
    assert s.behaviour.max_tracks == 2
    assert warnings == ()


# --- passwords ------------------------------------------------------------


def test_password_hash_and_verify() -> None:
    stored = hash_password(GOOD_PASSWORD, **FAST_SCRYPT)
    assert GOOD_PASSWORD not in stored
    assert stored.startswith("scrypt$1024$8$1$")
    assert verify_password(GOOD_PASSWORD, stored)
    assert not verify_password(GOOD_PASSWORD + "x", stored)
    assert not verify_password("", stored)


def test_password_hash_is_salted() -> None:
    assert hash_password(GOOD_PASSWORD, **FAST_SCRYPT) != hash_password(
        GOOD_PASSWORD, **FAST_SCRYPT
    )


def test_default_scrypt_parameters_verify() -> None:
    assert verify_password(GOOD_PASSWORD, hash_password(GOOD_PASSWORD))


@pytest.mark.parametrize("stored", [None, "", "x", "scrypt$1$2", "scrypt$1024$8$1$!!$!!"])
def test_verify_rejects_malformed(stored: str | None) -> None:
    assert not verify_password(GOOD_PASSWORD, stored)


def test_verify_rejects_excessive_cost() -> None:
    stored = hash_password(GOOD_PASSWORD, **FAST_SCRYPT).replace("$1024$", "$1048576$")
    assert not verify_password(GOOD_PASSWORD, stored)


def test_short_admin_password_rejected() -> None:
    with pytest.raises(ValueError, match="10"):
        hash_password("short", **FAST_SCRYPT)


def test_access_point_password_generation() -> None:
    values = {generate_access_point_password() for _ in range(20)}
    assert len(values) == 20
    for value in values:
        assert len(value) >= 12
        assert set(value) <= set(AP_PASSWORD_ALPHABET)
    assert len(generate_access_point_password(3)) == 12
    assert not set("0O1lI") & set(AP_PASSWORD_ALPHABET)


# --- storage --------------------------------------------------------------


def store_in(tmp_path: Path, **kwargs: Any) -> SettingsStore:
    return SettingsStore(tmp_path / "part" / "settings.json", **kwargs)


def test_round_trip(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    original = sample_settings()
    store.save(original)
    result = store.load()
    assert result.status is LoadStatus.LOADED
    assert result.problems == ()
    assert result.settings == original
    on_disk = json.loads(store.path.read_text(encoding="utf-8"))
    assert on_disk["schema_version"] == SCHEMA_VERSION
    assert on_disk["settings"]["network"]["ap_password"] == "abcdefghjkmn"
    assert (store.path.stat().st_mode & 0o777) == 0o600


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    result = store_in(tmp_path).load()
    assert result.status is LoadStatus.DEFAULTS_NO_FILE
    assert result.settings == Settings()


@pytest.mark.parametrize(
    "content",
    [b"", b"{not json", b"\xff\xfe", b"[]", b'{"schema_version": 1, "settings": 5}'],
)
def test_corrupt_file_keeps_defaults(tmp_path: Path, content: bytes) -> None:
    store = store_in(tmp_path)
    store.path.parent.mkdir()
    store.path.write_bytes(content)
    result = store.load()
    assert result.status is LoadStatus.DEFAULTS_INVALID
    assert result.settings == Settings()
    assert result.problems
    assert store.path.read_bytes() == content


def test_invalid_values_on_disk_are_reported_with_paths(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.path.parent.mkdir()
    doc = {"schema_version": 1, "settings": {"behaviour": {"cooldown_s": 999}}}
    store.path.write_text(json.dumps(doc))
    result = store.load()
    assert result.status is LoadStatus.DEFAULTS_INVALID
    assert result.problems == ("behaviour.cooldown_s: must be between 0 and 120, got 999",)


def test_deeply_nested_and_huge_files_do_not_crash(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.path.parent.mkdir()
    store.path.write_text("[" * 100000)
    assert store.load().status is LoadStatus.DEFAULTS_INVALID
    store.path.write_bytes(b" " * (1024 * 1024 + 1))
    assert store.load().status is LoadStatus.DEFAULTS_INVALID


def test_newer_schema_version_is_reported(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.path.parent.mkdir()
    store.path.write_text(json.dumps({"schema_version": SCHEMA_VERSION + 1, "settings": {}}))
    result = store.load()
    assert result.status is LoadStatus.DEFAULTS_INVALID
    assert "newer software" in result.problems[0]


def test_save_rejects_invalid_and_keeps_old_file(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.save(sample_settings())
    before = store.path.read_bytes()
    with pytest.raises(SettingsValidationError):
        store.save(Settings(behaviour=BehaviourSettings(cooldown_s=500)))
    assert store.path.read_bytes() == before


def test_failure_before_rename_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = store_in(tmp_path)
    old = sample_settings()
    store.save(old)
    before = store.path.read_bytes()

    def fail(self: Path, target: object) -> Path:
        raise OSError("power lost")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="power lost"):
        store.save(replace(old, tracklist=TracklistSettings(enabled=False, length=3)))
    monkeypatch.undo()
    assert store.path.read_bytes() == before
    assert store.load().settings == old
    assert [p.name for p in store.path.parent.iterdir() if p.name != "settings.json"] == []


def test_failure_while_writing_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "file.json"
    target.write_bytes(b"old")

    def fail(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("track_id_printer.settings.storage.os.fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        atomic_write(target, b"new")
    monkeypatch.undo()
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_atomic_write_fsyncs_file_and_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real_fsync = __import__("os").fsync

    def spy(fd: int) -> None:
        calls.append("fsync")
        real_fsync(fd)

    monkeypatch.setattr("track_id_printer.settings.storage.os.fsync", spy)
    atomic_write(tmp_path / "a.json", b"x")
    assert calls == ["fsync", "fsync"]


def test_write_hooks_wrap_the_write(tmp_path: Path) -> None:
    events: list[str] = []
    store = store_in(
        tmp_path,
        before_write=lambda: events.append("rw"),
        after_write=lambda: events.append("ro"),
    )
    store.save(Settings())
    assert events == ["rw", "ro"]
    with pytest.raises(SettingsValidationError):
        store.save(Settings(tracklist=TracklistSettings(length=99)))
    assert events == ["rw", "ro"]


def test_after_write_runs_when_writing_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    store = store_in(
        tmp_path,
        before_write=lambda: events.append("rw"),
        after_write=lambda: events.append("ro"),
    )

    def fail(self: Path, target: object) -> Path:
        raise OSError("boom")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="boom"):
        store.save(Settings())
    assert events == ["rw", "ro"]


def test_failing_before_write_hook_writes_nothing(tmp_path: Path) -> None:
    def refuse() -> None:
        raise OSError("remount failed")

    store = store_in(tmp_path, before_write=refuse)
    with pytest.raises(OSError, match="remount"):
        store.save(Settings())
    assert not store.path.exists()


# --- migration ------------------------------------------------------------

V0_DOCUMENT = {
    "logo": "logo.png",
    "header": "Welcome",
    "footer": "Bye",
    "qr_url": "https://example.org/x",
    "cooldown": 25,
    "wifi": [{"ssid": "First", "psk": "firstpassword"}, {"ssid": "Second"}],
    "obsolete": True,
}


def test_migrate_v0_document() -> None:
    migrated = migrate_document(V0_DOCUMENT)
    assert migrated["schema_version"] == SCHEMA_VERSION
    settings, _ = decode_settings(migrated["settings"])
    profile = settings.receipt.active
    assert (profile.logo_file, profile.header_text, profile.footer_text) == (
        "logo.png",
        "Welcome",
        "Bye",
    )
    assert profile.qr_mode is QrMode.FIXED
    assert profile.qr_url == "https://example.org/x"
    assert settings.behaviour.cooldown_s == 25
    assert [(n.ssid, n.password, n.priority) for n in settings.network.wifi] == [
        ("First", "firstpassword", 2),
        ("Second", "", 1),
    ]


def test_load_migrates_v0_file_without_rewriting(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.path.parent.mkdir()
    store.path.write_text(json.dumps(V0_DOCUMENT))
    result = store.load()
    assert result.status is LoadStatus.MIGRATED
    assert result.settings.behaviour.cooldown_s == 25
    assert json.loads(store.path.read_text()) == V0_DOCUMENT
    store.save(result.settings)
    assert store.load().status is LoadStatus.LOADED


def test_v0_document_keeps_the_serial_printer() -> None:
    settings, _ = decode_settings(migrate_document(V0_DOCUMENT)["settings"])
    assert settings.printer.transport is PrinterTransport.SERIAL


def test_migrate_v1_document_keeps_the_serial_printer_and_everything_else() -> None:
    v1 = {
        "schema_version": 1,
        "format": "track-id-printer-settings",
        "settings": {
            "printer": {"serial_speed_baud": 115200, "feed_lines": 2},
            "behaviour": {"cooldown_s": 30},
        },
    }
    migrated = migrate_document(v1)
    assert migrated["schema_version"] == SCHEMA_VERSION == 2
    assert migrated["format"] == "track-id-printer-settings"
    settings, _ = decode_settings(migrated["settings"])
    assert settings.printer.transport is PrinterTransport.SERIAL
    assert (settings.printer.serial_speed_baud, settings.printer.feed_lines) == (115200, 2)
    assert settings.behaviour.cooldown_s == 30
    assert v1["settings"]["printer"] == {"serial_speed_baud": 115200, "feed_lines": 2}  # type: ignore[index]


def test_migrate_v1_document_without_printer_or_settings() -> None:
    for v1 in ({"schema_version": 1, "settings": {}}, {"schema_version": 1}):
        settings, _ = decode_settings(migrate_document(v1)["settings"])
        assert settings.printer.transport is PrinterTransport.SERIAL


def test_a_new_document_defaults_to_bluetooth() -> None:
    settings, _ = decode_settings({})
    assert settings.printer.transport is PrinterTransport.BLUETOOTH


def test_bluetooth_printer_round_trips_through_the_file(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    printer = PrinterSettings(bluetooth_address="02:00:00:00:00:0A", bluetooth_channel=3)
    store.save(Settings(printer=printer))
    on_disk = json.loads(store.path.read_text())
    assert on_disk["settings"]["printer"]["transport"] == "bluetooth"
    assert on_disk["settings"]["printer"]["bluetooth_address"] == "02:00:00:00:00:0A"
    assert store.load().settings.printer == printer


def test_unknown_transport_is_rejected() -> None:
    with pytest.raises(SettingsValidationError, match=r"printer\.transport"):
        decode_settings({"printer": {"transport": "usb"}})


def test_migration_errors() -> None:
    with pytest.raises(MigrationError):
        migrate_document({"wifi": [{"psk": "no ssid"}]})
    with pytest.raises(MigrationError):
        migrate_document({"schema_version": "1"})
    with pytest.raises(MigrationError):
        migrate_document({"schema_version": -1})
    with pytest.raises(MigrationError):
        migrate_document("text")
    with pytest.raises(MigrationError):
        migrate_document({"schema_version": 1, "settings": {"printer": "serial"}})
    with pytest.raises(MigrationError):
        migrate_document({"schema_version": 1, "settings": []})


def test_current_version_is_returned_unchanged() -> None:
    doc = {"schema_version": SCHEMA_VERSION, "settings": {}}
    assert migrate_document(doc) is doc


# --- export and import ----------------------------------------------------


def test_export_excludes_secrets() -> None:
    settings = sample_settings()
    result = export_settings(settings)
    text = result.to_json()
    for secret in ("homepassword", "abcdefghjkmn", settings.system.admin_password_hash or "?"):
        assert secret not in text
    doc = result.document
    assert doc["format"] == "track-id-printer-settings"
    assert "ap_password" not in doc["settings"]["network"]
    assert "password" not in doc["settings"]["network"]["wifi"][0]
    assert "admin_password_hash" not in doc["settings"]["system"]
    assert doc["settings"]["network"]["wifi"][0]["ssid"] == "Home"


def test_import_round_trip_keeps_current_secrets() -> None:
    current = sample_settings()
    exported = export_settings(current).document
    other = replace(
        current,
        network=replace(current.network, ap_password="otherpassword1", wifi=()),
        system=replace(current.system, admin_password_hash=hash_password("another one!!", n=1024)),
    )
    result = import_settings(exported, other)
    assert result.settings.system.admin_password_hash == other.system.admin_password_hash
    assert result.settings.network.ap_password == "otherpassword1"
    assert result.settings.receipt == current.receipt
    assert result.settings.network.wifi_country == "DE"
    # Both networks are new on "other", so their passwords have to be typed again.
    assert [n.password for n in result.settings.network.wifi] == ["", ""]
    assert any("'Home'" in w for w in result.warnings)


def test_import_keeps_known_wifi_password() -> None:
    current = sample_settings()
    result = import_settings(export_settings(current).document, current)
    assert result.settings == current
    # Only the logo, which is not embedded here, is reported; no Wi-Fi password warning.
    assert len(result.warnings) == 1
    assert "logo.png" in result.warnings[0]


def test_import_ignores_passwords_in_document_with_warning() -> None:
    current = Settings()
    doc = export_settings(sample_settings()).document
    doc["settings"]["system"]["admin_password_hash"] = "scrypt$1$1$1$AA==$AA=="
    result = import_settings(doc, current)
    assert result.settings.system.admin_password_hash is None
    assert any("system.admin_password_hash" in w for w in result.warnings)


@pytest.mark.parametrize(
    "document",
    [
        [],
        {},
        {"format": "other", "schema_version": 1, "settings": {}},
        {"format": "track-id-printer-settings", "settings": {}},
        {"format": "track-id-printer-settings", "schema_version": 99, "settings": {}},
    ],
)
def test_import_rejects_foreign_documents(document: object) -> None:
    with pytest.raises(TransferError):
        import_settings(document, Settings())


def test_import_validates_fields_and_reports_all() -> None:
    doc = export_settings(Settings()).document
    doc["settings"]["behaviour"]["cooldown_s"] = 1000
    doc["settings"]["network"]["wifi"] = [{"ssid": ""}]
    with pytest.raises(SettingsValidationError) as caught:
        import_settings(doc, Settings())
    assert {i.path for i in caught.value.issues} == {"behaviour.cooldown_s", "network.wifi[0].ssid"}


def test_import_json_errors() -> None:
    with pytest.raises(TransferError, match="JSON"):
        import_json("{nope", Settings())
    with pytest.raises(TransferError, match="larger"):
        import_json(b" " * (13 * 1024 * 1024), Settings())
    result = import_json(export_settings(sample_settings()).to_json(), Settings())
    assert result.settings.behaviour.cooldown_s == 30


def test_invalid_import_never_replaces_working_config(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    working = sample_settings()
    store.save(working)
    before = store.path.read_bytes()
    doc = export_settings(working).document
    doc["settings"]["printer"]["serial_speed_baud"] = 1
    with pytest.raises(SettingsValidationError):
        commit_import(import_settings(doc, working), store)
    assert store.path.read_bytes() == before


def test_export_and_import_assets(tmp_path: Path) -> None:
    src_assets = tmp_path / "src"
    src_assets.mkdir()
    (src_assets / "logo.png").write_bytes(png_bytes())
    settings = sample_settings()
    exported = export_settings(settings, assets_dir=src_assets, include_assets=True)
    assert exported.warnings == ()
    assert set(exported.document["assets"]) == {"logo.png"}

    store = store_in(tmp_path / "dst")
    result = import_settings(exported.document, Settings(), assets_dir=store.assets_dir)
    assert set(result.assets) == {"logo.png"}
    commit_import(result, store)
    assert (store.assets_dir / "logo.png").read_bytes() == png_bytes()
    assert store.load().settings.receipt == settings.receipt


def test_export_without_embedding_and_missing_asset(tmp_path: Path) -> None:
    settings = sample_settings()
    assert "assets" not in export_settings(settings, assets_dir=tmp_path).document
    result = export_settings(settings, assets_dir=tmp_path, include_assets=True)
    assert result.document["assets"] == {}
    assert "logo.png" in result.warnings[0]


def test_export_skips_oversized_asset(tmp_path: Path) -> None:
    (tmp_path / "logo.png").write_bytes(b"0" * (1024 * 1024 + 1))
    result = export_settings(sample_settings(), assets_dir=tmp_path, include_assets=True)
    assert result.document["assets"] == {}
    assert "too large" in result.warnings[0]


def test_import_warns_about_missing_asset(tmp_path: Path) -> None:
    doc = export_settings(sample_settings()).document
    result = import_settings(doc, Settings(), assets_dir=tmp_path)
    assert any("logo.png" in w for w in result.warnings)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("logo.png", b"not an image"),
        ("../logo.png", png_bytes()),
        ("logo.exe", png_bytes()),
        ("logo.png", b"0" * (1024 * 1024 + 1)),
        ("logo.png", png_bytes((3000, 3000))),
        ("font.ttf", b"not a font"),
    ],
)
def test_import_rejects_bad_embedded_assets(name: str, data: bytes) -> None:
    doc = export_settings(sample_settings()).document
    doc["assets"] = {name: base64.b64encode(data).decode()}
    with pytest.raises(SettingsValidationError) as caught:
        import_settings(doc, Settings())
    assert caught.value.issues[0].path == f"assets[{name!r}]"


def test_import_rejects_bad_base64() -> None:
    doc = export_settings(sample_settings()).document
    doc["assets"] = {"logo.png": "***"}
    with pytest.raises(SettingsValidationError, match="Base64"):
        import_settings(doc, Settings())
    doc["assets"] = ["x"]
    with pytest.raises(SettingsValidationError):
        import_settings(doc, Settings())


def test_import_skips_unreferenced_assets() -> None:
    doc = export_settings(Settings()).document
    doc["assets"] = {"other.png": base64.b64encode(png_bytes()).decode()}
    result = import_settings(doc, Settings())
    assert result.assets == {}
    assert any("other.png" in w for w in result.warnings)


def test_settings_to_dict_is_json_serialisable() -> None:
    json.dumps(settings_to_dict(sample_settings(), include_secrets=True))


# --- conversion -----------------------------------------------------------


def test_to_selection_settings_and_cooldown() -> None:
    s = replace(
        Settings(),
        behaviour=BehaviourSettings(cooldown_s=45, max_tracks=1, mid_track_min_percent=20),
    )
    assert to_selection_settings(s) == SelectionSettings(1, 20.0, 90.0)
    assert to_cooldown_s(s) == 45.0


def test_to_receipt_layout_loads_logo(tmp_path: Path) -> None:
    (tmp_path / "logo.png").write_bytes(png_bytes((8, 4)))
    s = sample_settings()
    layout = to_receipt_layout(s, tmp_path)
    assert layout.logo is not None
    assert layout.logo.size == (8, 4)
    assert layout.paper_width_dots == PAPER_80MM_DOTS
    assert layout.fields == frozenset({TrackField.BPM, TrackField.KEY})
    assert layout.qr_mode is QrMode.TEMPLATE
    assert layout.logo_mode is LogoMode.THRESHOLD
    assert layout.header_text == "Hello {event}"


def test_to_receipt_layout_without_usable_logo(tmp_path: Path) -> None:
    s = sample_settings()
    assert to_receipt_layout(s, tmp_path).logo is None
    assert to_receipt_layout(s, None).logo is None
    (tmp_path / "logo.png").write_bytes(b"garbage")
    assert to_receipt_layout(s, tmp_path).logo is None


def test_to_receipt_layout_for_other_profile() -> None:
    s = sample_settings()
    layout = to_receipt_layout(s, None, s.receipt.profiles[0])
    assert layout.qr_mode is QrMode.OFF


def _bundled_font() -> bytes:
    from importlib import resources

    font = resources.files("track_id_printer.ticket") / "fonts" / "IBMPlexSans-Regular.ttf"
    return font.read_bytes()


def test_to_receipt_layout_applies_font_file_and_language(tmp_path: Path) -> None:
    data = _bundled_font()
    (tmp_path / "custom.ttf").write_bytes(data)
    profile = replace(ReceiptProfile(), font_file="custom.ttf", language="de")
    s = replace(Settings(), receipt=ReceiptSettings(profiles=(profile,), active_profile="Default"))
    layout = to_receipt_layout(s, tmp_path)
    assert layout.font_data == data
    assert layout.language == "de"
    assert to_receipt_layout(Settings(), tmp_path).font_data is None
    assert to_receipt_layout(Settings(), tmp_path).language == "en"


def test_to_receipt_layout_falls_back_to_the_bundled_font(tmp_path: Path) -> None:
    profile = replace(ReceiptProfile(), font_file="custom.ttf")
    s = replace(Settings(), receipt=ReceiptSettings(profiles=(profile,), active_profile="Default"))
    assert to_receipt_layout(s, tmp_path).font_data is None  # missing
    assert to_receipt_layout(s, None).font_data is None
    (tmp_path / "custom.ttf").write_bytes(b"not a font")
    assert to_receipt_layout(s, tmp_path).font_data is None  # broken
    (tmp_path / "custom.ttf").write_bytes(b"\x00" * (2 * 1024 * 1024 + 1))
    assert to_receipt_layout(s, tmp_path).font_data is None  # too large


def test_remove_assets_deletes_files_inside_the_write_window(tmp_path: Path) -> None:
    calls: list[str] = []
    store = SettingsStore(
        tmp_path / "settings.json",
        before_write=lambda: calls.append("before"),
        after_write=lambda: calls.append("after"),
    )
    store.write_assets({"a.png": b"1", "b.png": b"2"})
    calls.clear()
    store.remove_assets(["a.png", "missing.png"])
    assert calls == ["before", "after"]
    assert not (store.assets_dir / "a.png").exists()
    assert (store.assets_dir / "b.png").exists()
    calls.clear()
    store.remove_assets([])
    assert calls == []


@pytest.mark.parametrize("name", ["../settings.json", "sub/a.png", "", "/etc/passwd"])
def test_remove_assets_refuses_names_with_a_path(tmp_path: Path, name: str) -> None:
    (tmp_path / "settings.json").write_text("{}")
    store = SettingsStore(tmp_path / "settings.json")
    store.write_assets({"a.png": b"1"})
    with pytest.raises(ValueError, match="plain file names"):
        store.remove_assets(["a.png", name])
    assert (tmp_path / "settings.json").exists()
    assert (store.assets_dir / "a.png").exists()


def _gif_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("P", (4, 4)).save(buffer, format="GIF")
    return buffer.getvalue()


def test_import_rejects_a_logo_in_another_image_format(tmp_path: Path) -> None:
    # A GIF with a logo name is not decoded at all.
    document = export_settings(
        sample_settings(), assets_dir=tmp_path, include_assets=False
    ).document
    document["assets"] = {"logo.png": base64.b64encode(_gif_bytes()).decode("ascii")}
    with pytest.raises(SettingsValidationError, match="not a usable file"):
        import_settings(document, Settings(), assets_dir=tmp_path)


def test_loading_a_logo_refuses_other_image_formats(tmp_path: Path) -> None:
    (tmp_path / "logo.png").write_bytes(_gif_bytes())
    assert load_logo(tmp_path, "logo.png") is None
    (tmp_path / "good.png").write_bytes(png_bytes())
    assert load_logo(tmp_path, "good.png") is not None
