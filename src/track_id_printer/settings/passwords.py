# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Password handling: salted scrypt hashes for the admin password, generated AP password.

The admin password is only ever stored as a hash. The access point password is
different: it must be printed on a receipt, so it is stored in plain text and
generated randomly at first start.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from typing import Final

MIN_ADMIN_PASSWORD_LENGTH: Final = 10
MAX_ADMIN_PASSWORD_LENGTH: Final = 128
MIN_AP_PASSWORD_LENGTH: Final = 12
MAX_AP_PASSWORD_LENGTH: Final = 63
"""WPA2 passphrases have at most 63 characters."""

AP_PASSWORD_ALPHABET: Final = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"  # noqa: S105
"""Letters and digits without look-alikes (0 O 1 l I), so a printed password is easy to type."""
DEFAULT_AP_PASSWORD_LENGTH: Final = 16

SCRYPT_N: Final = 2**14
"""Cost parameter: 16 MiB of memory, a fraction of a second on a Raspberry Pi Zero 2 W."""
SCRYPT_R: Final = 8
SCRYPT_P: Final = 1

_SCHEME: Final = "scrypt"
_SALT_BYTES: Final = 16
_KEY_BYTES: Final = 32
_MIN_N: Final = 2**10
_MAX_N: Final = 2**15
"""Upper bounds keep a manipulated settings file from demanding unbounded memory."""
_MAX_R: Final = 16
_MAX_P: Final = 4


def _derive(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    """Run scrypt with a memory limit that fits the parameters."""
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=length, maxmem=256 * n * r
    )


def check_admin_password(password: str) -> str | None:
    """Return a message if the password is not acceptable, else ``None``."""
    if not MIN_ADMIN_PASSWORD_LENGTH <= len(password) <= MAX_ADMIN_PASSWORD_LENGTH:
        return f"must be {MIN_ADMIN_PASSWORD_LENGTH} to {MAX_ADMIN_PASSWORD_LENGTH} characters long"
    return None


def hash_password(password: str, *, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> str:
    """Hash an admin password with a fresh random salt.

    Returns ``scrypt$n$r$p$salt$hash`` (salt and hash in Base64). Raises
    :class:`ValueError` if the password is too short or too long.
    """
    problem = check_admin_password(password)
    if problem is not None:
        raise ValueError(f"admin password {problem}")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _derive(password, salt, n, r, p, _KEY_BYTES)
    return "$".join(
        (
            _SCHEME,
            str(n),
            str(r),
            str(p),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def _parse_hash(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    """Split a stored hash into its parts, or ``None`` if it is not well-formed."""
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != _SCHEME:
        return None
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4], validate=True)
        digest = base64.b64decode(parts[5], validate=True)
    except (ValueError, binascii.Error):
        return None
    if not (_MIN_N <= n <= _MAX_N and n & (n - 1) == 0):
        return None
    if not (1 <= r <= _MAX_R and 1 <= p <= _MAX_P):
        return None
    if len(salt) < 8 or not 16 <= len(digest) <= 64:
        return None
    return n, r, p, salt, digest


def is_valid_password_hash(stored: str) -> bool:
    """Whether the string is a well-formed hash produced by :func:`hash_password`."""
    return _parse_hash(stored) is not None


def verify_password(password: str, stored: str | None) -> bool:
    """Check a password against a stored hash in constant time; never raises."""
    if stored is None:
        return False
    parsed = _parse_hash(stored)
    if parsed is None:
        return False
    n, r, p, salt, digest = parsed
    try:
        candidate = _derive(password, salt, n, r, p, len(digest))
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(candidate, digest)


def generate_access_point_password(length: int = DEFAULT_AP_PASSWORD_LENGTH) -> str:
    """Generate a random access point password of at least 12 characters."""
    length = min(max(length, MIN_AP_PASSWORD_LENGTH), MAX_AP_PASSWORD_LENGTH)
    return "".join(secrets.choice(AP_PASSWORD_ALPHABET) for _ in range(length))
