# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The manifest of an update bundle (ADR 0015, ADR 0022) with strict parsing.

The manifest is UTF-8 JSON and the signature covers its exact bytes.
:func:`parse_manifest` accepts nothing but the documented shape: no unknown
keys, no duplicate keys, no wrong types, no unsafe file names. Format 1 lists
wheels only; format 2 adds ``system``, the system files of the image, checked
against the allow-list of :mod:`track_id_printer.update.system_files`.

Versions use a deliberately small subset of PEP 440, in canonical form only:
``N(.N)*`` with optional ``aN``/``bN``/``rcN``, ``.postN`` and ``.devN``. No
epoch, no local part, no alternative spellings. This keeps the parser short and
makes a version safe to use as a directory name.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Final

from track_id_printer.update.system_files import (
    SystemFile,
    SystemFilesError,
    parse_system_entries,
)

FORMAT_VERSION: Final = 1
"""Bundle format without system files (wheels only)."""
SYSTEM_FORMAT_VERSION: Final = 2
"""Bundle format with system files of the image (ADR 0022)."""
SUPPORTED_FORMATS: Final = (FORMAT_VERSION, SYSTEM_FORMAT_VERSION)

MAX_MANIFEST_BYTES: Final = 64 * 1024
MAX_FILES: Final = 64
MAX_FILE_BYTES: Final = 100 * 1024 * 1024
"""Upper bound for one payload file (the bundle limit is checked separately)."""

PAYLOAD_PREFIX: Final = "payload/"

_VERSION: Final = re.compile(
    r"(?P<release>\d{1,9}(?:\.\d{1,9}){0,7})"
    r"(?:(?P<pre_kind>a|b|rc)(?P<pre_number>\d{1,9}))?"
    r"(?:\.post(?P<post>\d{1,9}))?"
    r"(?:\.dev(?P<dev>\d{1,9}))?"
)
_NAME: Final = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?")
_TAG: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]{0,63}")
_KEY_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
# At most 100 characters: the name field of a ustar header (ADR 0015).
_WHEEL_FILE: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}\.whl")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_PRE_RANK: Final = {"a": 0, "b": 1, "rc": 2}


class ManifestError(ValueError):
    """The manifest is malformed or violates the format."""


@dataclass(frozen=True, slots=True, eq=False)
class Version:
    """A PEP 440 version (subset); ordered and compared like PEP 440 does."""

    text: str
    release: tuple[int, ...]
    pre: tuple[int, int] | None = None
    post: int | None = None
    dev: int | None = None

    @classmethod
    def parse(cls, text: object) -> Version:
        """Parse the canonical form or raise :class:`ManifestError`."""
        match = _VERSION.fullmatch(text) if isinstance(text, str) else None
        if match is None:
            raise ManifestError(f"not a supported version: {text!r}")
        pre = None
        if match["pre_kind"] is not None:
            pre = (_PRE_RANK[match["pre_kind"]], int(match["pre_number"]))
        return cls(
            text=match.string,
            release=tuple(int(part) for part in match["release"].split(".")),
            pre=pre,
            post=None if match["post"] is None else int(match["post"]),
            dev=None if match["dev"] is None else int(match["dev"]),
        )

    def sort_key(self) -> tuple[tuple[int, ...], tuple[int, int], int, int]:
        """Return a key that orders versions as PEP 440 does."""
        release = self.release
        while len(release) > 1 and release[-1] == 0:
            release = release[:-1]
        if self.pre is None and self.post is None and self.dev is not None:
            pre = (-1, 0)  # a dev release of a final sorts before its pre-releases
        elif self.pre is None:
            pre = (3, 0)  # final releases sort after pre-releases
        else:
            pre = self.pre
        post = -1 if self.post is None else self.post
        dev = 1 << 62 if self.dev is None else self.dev
        return (release, pre, post, dev)

    def __eq__(self, other: object) -> bool:
        """Equal if PEP 440 says so (``1.0`` equals ``1.0.0``)."""
        return isinstance(other, Version) and self.sort_key() == other.sort_key()

    def __hash__(self) -> int:
        """Hash consistent with :meth:`__eq__`."""
        return hash(self.sort_key())

    def __lt__(self, other: Version) -> bool:
        """Order by PEP 440."""
        return self.sort_key() < other.sort_key()

    def __le__(self, other: Version) -> bool:
        """Order by PEP 440."""
        return self.sort_key() <= other.sort_key()

    def __gt__(self, other: Version) -> bool:
        """Order by PEP 440."""
        return self.sort_key() > other.sort_key()

    def __ge__(self, other: Version) -> bool:
        """Order by PEP 440."""
        return self.sort_key() >= other.sort_key()

    def __str__(self) -> str:
        """Return the version as written."""
        return self.text


@dataclass(frozen=True, slots=True)
class Target:
    """What a bundle is built for, and what a device offers."""

    python_tag: str
    platform_tag: str
    image_api: int

    def __post_init__(self) -> None:
        """Validate the tags."""
        for label, value in (("python_tag", self.python_tag), ("platform_tag", self.platform_tag)):
            if not _TAG.fullmatch(value):
                raise ManifestError(f"invalid target {label}: {value!r}")
        if isinstance(self.image_api, bool) or self.image_api < 0:
            raise ManifestError(f"invalid target image_api: {self.image_api!r}")


@dataclass(frozen=True, slots=True)
class FileEntry:
    """One payload member: path inside the archive, size and SHA-256."""

    path: str
    size: int
    sha256: str

    @property
    def name(self) -> str:
        """The flat file name below ``payload/``."""
        return self.path.removeprefix(PAYLOAD_PREFIX)


@dataclass(frozen=True, slots=True)
class Manifest:
    """The parsed manifest of an update bundle."""

    format: int
    name: str
    version: Version
    target: Target
    key_id: str
    files: tuple[FileEntry, ...]
    min_version: Version
    system: tuple[SystemFile, ...] = ()
    """System files of the image (format 2 only, ADR 0022)."""

    def to_json(self) -> bytes:
        """Serialise deterministically; the result is what gets signed."""
        document: dict[str, object] = {
            "format": self.format,
            "name": self.name,
            "version": self.version.text,
            "target": {
                "python_tag": self.target.python_tag,
                "platform_tag": self.target.platform_tag,
                "image_api": self.target.image_api,
            },
            "key_id": self.key_id,
            "files": [
                {"path": item.path, "size": item.size, "sha256": item.sha256} for item in self.files
            ],
            "min_version": self.min_version.text,
        }
        if self.format >= SYSTEM_FORMAT_VERSION:
            document["system"] = [item.to_json() for item in self.system]
        return (json.dumps(document, indent=2, ensure_ascii=True) + "\n").encode("ascii")


def is_valid_key_id(value: str) -> bool:
    """Tell whether ``value`` can be a key id (and thus a file name stem)."""
    return _KEY_ID.fullmatch(value) is not None


def is_valid_payload_name(value: str) -> bool:
    """Tell whether ``value`` is a flat wheel file name."""
    return _WHEEL_FILE.fullmatch(value) is not None


def is_valid_name(value: str) -> bool:
    """Tell whether ``value`` is a valid application name."""
    return _NAME.fullmatch(value) is not None


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ManifestError(f"invalid JSON constant {name}")


def _object(value: Any, where: str, keys: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{where} must be an object")
    missing = keys - value.keys()
    unknown = value.keys() - keys
    if missing:
        raise ManifestError(f"{where}: missing {', '.join(sorted(missing))}")
    if unknown:
        raise ManifestError(f"{where}: unknown {', '.join(sorted(unknown))}")
    return value


def _integer(value: Any, where: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"{where} must be an integer")
    if not minimum <= value <= maximum:
        raise ManifestError(f"{where} must be between {minimum} and {maximum}")
    return value


def _string(value: Any, where: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ManifestError(f"{where} is invalid: {value!r}")
    return value


def _file_entry(value: Any, index: int) -> FileEntry:
    where = f"files[{index}]"
    item = _object(value, where, frozenset({"path", "size", "sha256"}))
    path = item["path"]
    if (
        not isinstance(path, str)
        or not path.startswith(PAYLOAD_PREFIX)
        or not is_valid_payload_name(path.removeprefix(PAYLOAD_PREFIX))
    ):
        raise ManifestError(f"{where}.path must be payload/<name>.whl with a flat name")
    size = _integer(item["size"], f"{where}.size", minimum=1, maximum=MAX_FILE_BYTES)
    sha256 = _string(item["sha256"], f"{where}.sha256", _SHA256)
    return FileEntry(path=path, size=size, sha256=sha256)


def parse_manifest(data: bytes) -> Manifest:
    """Parse and validate the exact manifest bytes or raise :class:`ManifestError`."""
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError(f"manifest is larger than {MAX_MANIFEST_BYTES} bytes")
    try:
        parsed = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_reject_duplicates,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, RecursionError) as error:
        raise ManifestError(f"manifest is not valid UTF-8 JSON: {error}") from error
    except json.JSONDecodeError as error:
        raise ManifestError(f"manifest is not valid JSON: {error}") from error
    if not isinstance(parsed, dict):
        raise ManifestError("manifest must be an object")
    format_version = _integer(parsed.get("format"), "format", minimum=0, maximum=1 << 31)
    if format_version not in SUPPORTED_FORMATS:
        raise ManifestError(f"unsupported bundle format {format_version}")
    keys = {"format", "name", "version", "target", "key_id", "files", "min_version"}
    if format_version >= SYSTEM_FORMAT_VERSION:
        keys.add("system")
    top = _object(parsed, "manifest", frozenset(keys))
    target_data = _object(
        top["target"], "target", frozenset({"python_tag", "platform_tag", "image_api"})
    )
    target = Target(
        python_tag=_string(target_data["python_tag"], "target.python_tag", _TAG),
        platform_tag=_string(target_data["platform_tag"], "target.platform_tag", _TAG),
        image_api=_integer(
            target_data["image_api"], "target.image_api", minimum=0, maximum=1 << 31
        ),
    )
    raw_files = top["files"]
    if not isinstance(raw_files, list) or not 1 <= len(raw_files) <= MAX_FILES:
        raise ManifestError(f"files must be a list of 1 to {MAX_FILES} entries")
    files = tuple(_file_entry(item, index) for index, item in enumerate(raw_files))
    if len({item.path for item in files}) != len(files):
        raise ManifestError("files contains a path twice")
    try:
        system = parse_system_entries(top["system"]) if "system" in top else ()
    except SystemFilesError as error:
        raise ManifestError(str(error)) from error
    return Manifest(
        format=format_version,
        name=_string(top["name"], "name", _NAME),
        version=Version.parse(top["version"]),
        target=target,
        key_id=_string(top["key_id"], "key_id", _KEY_ID),
        files=files,
        min_version=Version.parse(top["min_version"]),
        system=system,
    )
