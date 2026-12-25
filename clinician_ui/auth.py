"""Bedside sign-in: a user code and a PIN, checked against a local file.

Add or change a user: python3 -m clinician_ui.auth <user code> <users file>
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

log = logging.getLogger("clinician_ui.auth")

SESSION_S = 300.0
MAX_FAILURES = 5
LOCKOUT_S = 60.0
ITERATIONS = 200_000
USER_CODE = re.compile(r"[A-Za-z0-9_-]{1,32}")
PIN = re.compile(r"[0-9]{6,12}")


class SignInError(Exception):
    """Sign-in refused; the message is shown to the user."""


def hash_pin(pin: str, salt: Optional[str] = None, iterations: int = ITERATIONS) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), iterations).hex()
    return f"{iterations}${salt}${digest}"


def pin_matches(pin: str, stored: str) -> bool:
    iterations, salt, _ = stored.split("$")
    return hmac.compare_digest(hash_pin(pin, salt, int(iterations)), stored)


class Sessions:
    """Signed-in users, kept in memory: a restart signs everyone out.

    A session ends SESSION_S after its last acknowledgement, because a bedside screen is shared.
    """

    def __init__(self, users_file: Optional[Path], clock: Callable[[], float] = time.monotonic) -> None:
        self._users_file = users_file
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: Dict[str, Tuple[str, float]] = {}
        self._failures: Dict[str, Tuple[int, float]] = {}
        # Compared for an unknown user, so that the answer takes as long as for a known one.
        self._decoy = hash_pin(secrets.token_hex(8))

    def configured(self) -> bool:
        return bool(self._users())

    def sign_in(self, user: str, pin: str) -> str:
        """Return a new session token, or raise SignInError."""
        with self._lock:  # one check at a time: hashing must not starve the alarm display
            users = self._users()
            if not users:
                raise SignInError("Sign-in is not set up on this device")
            now = self._clock()
            failures, last = self._failures.get(user, (0, now))
            if now - last >= LOCKOUT_S:
                failures = 0
            if failures >= MAX_FAILURES:
                raise SignInError("Too many attempts. Wait a minute and try again")
            matches = pin_matches(pin, users.get(user, self._decoy))
            if user not in users or not matches:
                self._failures = {u: f for u, f in self._failures.items() if now - f[1] < LOCKOUT_S}
                self._failures[user] = (failures + 1, now)
                log.warning("Sign-in refused")
                raise SignInError("Wrong user code or PIN")
            self._failures.pop(user, None)
            self._sessions = {t: s for t, s in self._sessions.items() if s[1] > now}
            token = secrets.token_urlsafe(32)
            self._sessions[token] = (user, now + SESSION_S)
            log.info("Signed in: %s", user)
            return token

    def sign_out(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    def user(self, token: str, extend: bool = False) -> Tuple[Optional[str], float]:
        """The signed-in user and the seconds left, or (None, 0)."""
        with self._lock:
            now = self._clock()
            user, expires = self._sessions.get(token, (None, now))
            if user is None or expires <= now:
                self._sessions.pop(token, None)
                return None, 0.0
            if extend:
                expires = now + SESSION_S
                self._sessions[token] = (user, expires)
            return user, expires - now

    def _users(self) -> Dict[str, str]:
        """Read on every use, so that a new user needs no restart."""
        if self._users_file is None:
            return {}
        try:
            users = json.loads(self._users_file.read_text(encoding="utf-8"))
            valid = isinstance(users, dict) and all(_HASH.fullmatch(str(h)) for h in users.values())
        except (OSError, ValueError) as exc:
            log.error("Cannot read users from %s: %s", self._users_file, exc)
            return {}
        if not valid:
            log.error("Users file %s is not valid", self._users_file)
            return {}
        return users


_HASH = re.compile(r"[1-9][0-9]{0,6}\$(?:[0-9a-f]{2})+\$[0-9a-f]{64}")


def main(argv: List[str]) -> int:
    if len(argv) != 2 or not USER_CODE.fullmatch(argv[0]):
        print("Usage: python3 -m clinician_ui.auth <user code> <users file>", file=sys.stderr)
        print("The user code is up to 32 letters, digits, - or _. Do not use a name.", file=sys.stderr)
        return 2
    pin = getpass.getpass("PIN (6 to 12 digits): ")
    if not PIN.fullmatch(pin) or getpass.getpass("Repeat PIN: ") != pin:
        print("The PIN must be 6 to 12 digits, entered the same way twice.", file=sys.stderr)
        return 1
    path = Path(argv[1])
    users = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    users[argv[0]] = hash_pin(pin)
    temporary = path.with_name(path.name + ".new")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        json.dump(users, fh, indent=2)
    temporary.replace(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
