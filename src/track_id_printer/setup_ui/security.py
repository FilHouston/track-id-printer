# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small security helpers: CSRF tokens, login throttling, session fingerprint."""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Final

MAX_FAILURES: Final = 5
LOCK_SECONDS: Final = 60.0
_MAX_TRACKED_CLIENTS: Final = 256
GLOBAL_MAX_FAILURES: Final = 15
"""Failures from all clients within the window that lock every login attempt."""
GLOBAL_WINDOW_SECONDS: Final = 300.0
GLOBAL_BASE_LOCK_SECONDS: Final = 30.0
GLOBAL_MAX_LOCK_SECONDS: Final = 900.0
GLOBAL_FORGET_SECONDS: Final = 3600.0
"""Quiet time after a global lock that resets the backoff."""
MAX_SESSIONS: Final = 32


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
        global_max_failures: int = GLOBAL_MAX_FAILURES,
    ) -> None:
        """Create a throttle that reads time from ``clock`` (seconds)."""
        self._clock = clock
        self._max_failures = max_failures
        self._lock_seconds = lock_seconds
        self._state: dict[str, tuple[int, float]] = {}
        """Client key to failure count and the time until which it is locked."""
        self._global_max_failures = global_max_failures
        self._global_failures: deque[float] = deque()
        """Times of recent failures of all clients together."""
        self._global_until = 0.0
        self._global_level = 0
        """How often the global lock was triggered in a row; the lock time doubles with it."""
        self._mutex = threading.Lock()

    def seconds_locked(self, key: str) -> int:
        """Return the whole seconds the client must still wait, 0 if it may try.

        Besides the lock of the client itself, a global lock applies to everyone
        when many clients together failed (an attacker rotating addresses).
        """
        with self._mutex:
            now = self._clock()
            if self._global_level and now - self._global_until > GLOBAL_FORGET_SECONDS:
                self._global_level = 0
            failures, until = self._state.get(key, (0, 0.0))
            remaining = max(until, self._global_until) - now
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
            self._record_global_failure(now)
            failures, until = self._state.get(key, (0, 0.0))
            failures += 1
            if failures >= self._max_failures:
                until = now + self._lock_seconds
            self._state[key] = (failures, until)

    def _record_global_failure(self, now: float) -> None:
        """Count a failure of any client; too many in a window lock all, ever longer."""
        window = self._global_failures
        window.append(now)
        while window and now - window[0] > GLOBAL_WINDOW_SECONDS:
            window.popleft()
        if len(window) >= self._global_max_failures:
            window.clear()
            self._global_level += 1
            lock = min(
                GLOBAL_BASE_LOCK_SECONDS * 2 ** (self._global_level - 1), GLOBAL_MAX_LOCK_SECONDS
            )
            self._global_until = now + lock

    def record_success(self, key: str) -> None:
        """Forget earlier failures of the client and the global backoff."""
        with self._mutex:
            self._state.pop(key, None)
            self._global_failures.clear()
            self._global_level = 0


class SessionRegistry:
    """Server-side list of valid session ids, so that a stolen cookie can be revoked."""

    def __init__(self, *, limit: int = MAX_SESSIONS) -> None:
        """Keep at most ``limit`` sessions; the oldest ones drop out."""
        self._limit = limit
        self._ids: OrderedDict[str, None] = OrderedDict()
        self._mutex = threading.Lock()

    def create(self) -> str:
        """Register and return a new random session id."""
        sid = new_token()
        with self._mutex:
            self._ids[sid] = None
            while len(self._ids) > self._limit:
                self._ids.popitem(last=False)
        return sid

    def is_valid(self, sid: object) -> bool:
        """Whether ``sid`` is a registered session id."""
        if not isinstance(sid, str):
            return False
        with self._mutex:
            return any(tokens_match(known, sid) for known in self._ids)

    def revoke(self, sid: object) -> None:
        """Forget one session id."""
        if isinstance(sid, str):
            with self._mutex:
                self._ids.pop(sid, None)

    def revoke_all(self) -> None:
        """Forget all session ids."""
        with self._mutex:
            self._ids.clear()
