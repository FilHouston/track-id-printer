# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the update manifest and the version subset."""

from __future__ import annotations

import copy
import json

import pytest

from track_id_printer.update.manifest import (
    MAX_MANIFEST_BYTES,
    ManifestError,
    Version,
    parse_manifest,
)
from update_builders import manifest_document, system_entry

FILES = {"payload/app-1.0-py3-none-any.whl": b"wheel bytes"}
UNIT = "/etc/systemd/system/track-id-printer.service"


def _document(**changes: object) -> bytes:
    return json.dumps({**manifest_document(FILES), **changes}).encode()


def test_valid_manifest_round_trips() -> None:
    manifest = parse_manifest(_document(version="1.2.3rc1", min_version="1.0"))
    assert manifest.version.text == "1.2.3rc1"
    assert manifest.files[0].name == "app-1.0-py3-none-any.whl"
    assert parse_manifest(manifest.to_json()) == manifest


def _mutate(path: list[str | int], value: object) -> bytes:
    document = copy.deepcopy(manifest_document(FILES))
    node: object = document
    for step in path[:-1]:
        node = node[step]  # type: ignore[index]
    if value is ...:
        del node[path[-1]]  # type: ignore[attr-defined]
    else:
        node[path[-1]] = value  # type: ignore[index]
    return json.dumps(document).encode()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_mutate(["format"], 3), "unsupported bundle format"),
        (_mutate(["format"], 2), "missing system"),
        (_mutate(["system"], []), "unknown system"),
        (_mutate(["format"], True), "must be an integer"),
        (_mutate(["format"], "1"), "must be an integer"),
        (_mutate(["name"], "Track ID"), "name is invalid"),
        (_mutate(["name"], ...), "missing name"),
        (_mutate(["version"], "1.0-beta"), "not a supported version"),
        (_mutate(["version"], "v1.0"), "not a supported version"),
        (_mutate(["version"], "1!1.0"), "not a supported version"),
        (_mutate(["version"], "1.0+local"), "not a supported version"),
        (_mutate(["version"], 1.0), "not a supported version"),
        (_mutate(["min_version"], "../1"), "not a supported version"),
        (_mutate(["key_id"], "../key"), "key_id is invalid"),
        (_mutate(["target", "image_api"], -1), "between"),
        (_mutate(["target", "image_api"], "1"), "must be an integer"),
        (_mutate(["target", "python_tag"], "cp 312"), "python_tag is invalid"),
        (_mutate(["target", "extra"], 1), "unknown extra"),
        (_mutate(["extra"], 1), "unknown extra"),
        (_mutate(["files"], []), "files must be a list"),
        (_mutate(["files"], "payload/a.whl"), "files must be a list"),
        (_mutate(["files", 0, "path"], "payload/../evil.whl"), "flat name"),
        (_mutate(["files", 0, "path"], "/payload/a.whl"), "flat name"),
        (_mutate(["files", 0, "path"], "payload/sub/a.whl"), "flat name"),
        (_mutate(["files", 0, "path"], "payload/a.tar.gz"), "flat name"),
        (_mutate(["files", 0, "path"], "a.whl"), "flat name"),
        (_mutate(["files", 0, "size"], 0), "between"),
        (_mutate(["files", 0, "size"], 10**12), "between"),
        (_mutate(["files", 0, "sha256"], "ABC"), "sha256 is invalid"),
        (_mutate(["files", 0, "sha256"], "A" * 64), "sha256 is invalid"),
        (b'{"format": 1, "format": 1}', "duplicate key"),
        (b'{"format": NaN}', "invalid JSON constant"),
        (b"not json", "not valid JSON"),
        (b"\xff\xfe", "not valid UTF-8"),
        (b"[]", "must be an object"),
        (b" " * (MAX_MANIFEST_BYTES + 1), "larger than"),
    ],
)
def test_invalid_manifests_are_rejected(data: bytes, message: str) -> None:
    with pytest.raises(ManifestError, match=message):
        parse_manifest(data)


def test_duplicate_file_paths_are_rejected() -> None:
    document = manifest_document(FILES)
    document["files"] = [*document["files"], *document["files"]]  # type: ignore[misc]
    with pytest.raises(ManifestError, match="twice"):
        parse_manifest(json.dumps(document).encode())


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("1.0", "1.1"),
        ("1.9", "1.10"),
        ("1.0", "2"),
        ("1.0.dev1", "1.0a1"),
        ("1.0a1", "1.0a2"),
        ("1.0a2", "1.0b1"),
        ("1.0b1", "1.0rc1"),
        ("1.0rc1", "1.0"),
        ("1.0", "1.0.post1"),
        ("1.0.post1", "1.0.1"),
        ("1.0a1.dev1", "1.0a1"),
        ("1.0.post1.dev1", "1.0.post1"),
        ("1.0.1.dev3", "1.0.1"),
    ],
)
def test_version_order(older: str, newer: str) -> None:
    assert Version.parse(older) < Version.parse(newer)
    assert Version.parse(newer) > Version.parse(older)
    assert Version.parse(older) != Version.parse(newer)


def test_trailing_zeros_do_not_matter() -> None:
    assert Version.parse("1.0") == Version.parse("1.0.0")
    assert hash(Version.parse("1.0")) == hash(Version.parse("1.0.0"))
    assert Version.parse("1.0") <= Version.parse("1.0.0") <= Version.parse("1")


# --- Format 2: system files (ADR 0022) -----------------------------------------------------------


def _system_document(*entries: dict[str, object]) -> dict[str, object]:
    return {**manifest_document(FILES), "format": 2, "system": list(entries)}


def test_format_2_with_system_files_round_trips() -> None:
    document = _system_document(
        system_entry(UNIT, b"[Unit]\n"),
        system_entry("/usr/local/lib/track-id-printer/privileged-action", b"#!/bin/sh\n", "0755"),
    )
    manifest = parse_manifest(json.dumps(document).encode())
    assert manifest.format == 2
    assert [item.path for item in manifest.system] == [
        UNIT,
        "/usr/local/lib/track-id-printer/privileged-action",
    ]
    assert manifest.system[1].mode == 0o755
    assert manifest.system[0].member == "system/etc/systemd/system/track-id-printer.service"
    assert parse_manifest(manifest.to_json()) == manifest


def test_format_2_may_carry_no_system_files() -> None:
    assert parse_manifest(json.dumps(_system_document()).encode()).system == ()


def test_format_1_serialises_without_a_system_key() -> None:
    manifest = parse_manifest(_document())
    assert b"system" not in manifest.to_json()


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (system_entry("/etc/shadow", b"x"), "not an allowed system file"),
        (system_entry("/etc/systemd/system/../../shadow", b"x"), "not an allowed"),
        (system_entry("etc/nftables.conf", b"x"), "not an allowed"),
        (system_entry("/etc/systemd/system/tip-boot-guard.service", b"x"), "not an allowed"),
        (system_entry("/usr/local/lib/track-id-printer/boot-guard.py", b"x", "0755"), "allowed"),
        (system_entry(UNIT, b"x", "0755"), "must have mode 0644"),
        (system_entry(UNIT, b"x", "0600"), "mode must be"),
        (system_entry(UNIT, b"x", "420"), "mode must be"),
        ({**system_entry(UNIT, b"x"), "mode": 420}, "mode must be"),
        ({**system_entry(UNIT, b"x"), "size": True}, "size must be an integer"),
        ({**system_entry(UNIT, b"x"), "size": 10**9}, "invalid size"),
        ({**system_entry(UNIT, b"x"), "sha256": "x"}, "invalid sha256"),
        ({**system_entry(UNIT, b"x"), "owner": "root"}, "exactly path"),
    ],
)
def test_invalid_system_entries_are_rejected(entry: dict[str, object], message: str) -> None:
    with pytest.raises(ManifestError, match=message):
        parse_manifest(json.dumps(_system_document(entry)).encode())


def test_duplicate_system_paths_are_rejected() -> None:
    entry = system_entry(UNIT, b"x")
    with pytest.raises(ManifestError, match="twice"):
        parse_manifest(json.dumps(_system_document(entry, entry)).encode())
