# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small security helpers: CSRF tokens, login throttling, session fingerprint."""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
from collections.abc import Callable
from typing import Final

MAX_FAILURES: Final = 5
LOCK_SECONDS: Final = 60.0
_MAX_TRACKED_CLIENTS: Final = 256


def new_token() -> str:
    """Return an unguessable URL-safe token."""
    return secrets.token_urlsafe(32)


def tokens_match(expected: str, given: str) -> bool:
    """Compare two tokens in constant time."""
    return hmac.compare_digest(expected.encode(), given.encode())


def password_fingerprint(password_hash: str | None) -> str:
    """Short fingerprint of the stored hash; a session ends when the password changes."""
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


class LoginThrottle:
    """Locks a client for a while after too many failed password attempts."""

    def __init__(
        self,
        clock: Callable[[], float],
        *,
        max_failures: int = MAX_FAILURES,
        lock_seconds: float = LOCK_SECONDS,
    ) -> None:
        """Create a throttle that reads time from ``clock`` (seconds)."""
        self._clock = clock
        self._max_failures = max_failures
        self._lock_seconds = lock_seconds
        self._state: dict[str, tuple[int, float]] = {}
        """Client key to failure count and the time until which it is locked."""
        self._mutex = threading.Lock()

    def seconds_locked(self, key: str) -> int:
        """Return the whole seconds the client must still wait, 0 if it may try."""
        with self._mutex:
            failures, until = self._state.get(key, (0, 0.0))
            remaining = until - self._clock()
            if remaining > 0:
                return math.ceil(remaining)
            if failures >= self._max_failures:
                del self._state[key]
            return 0

    def record_failure(self, key: str) -> None:
        """Count a failed attempt; the fifth in a row starts the lock."""
        with self._mutex:
            now = self._clock()
            if len(self._state) >= _MAX_TRACKED_CLIENTS:
                self._state = {k: v for k, v in self._state.items() if v[1] > now}
            failures, until = self._state.get(key, (0, 0.0))
            failures += 1
            if failures >= self._max_failures:
                until = now + self._lock_seconds
            self._state[key] = (failures, until)

    def record_success(self, key: str) -> None:
        """Forget earlier failures of the client."""
        with self._mutex:
            self._state.pop(key, None)
