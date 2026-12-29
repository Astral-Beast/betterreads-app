"""Passwords, sessions, invites and the limit on sign-in attempts."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import sqlite3
import threading
import time

SESSION_SECONDS = 180 * 24 * 3600
INVITE_SECONDS = 7 * 24 * 3600
MIN_PASSWORD = 10
MAX_PASSWORD = 200

_N, _R, _P = 2**15, 8, 3
# Each hash needs about 32 MB, so a burst of sign-ins must not run all at once.
_hashing = threading.Semaphore(2)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _hashing:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32
        )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _N, _R, _P)
    parts = (base64.b64encode(b).decode() for b in (salt, digest))
    return "$".join(["scrypt", str(_N), str(_R), str(_P), *parts])


def check_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    actual = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, base64.b64decode(digest))


# Checked when the username is unknown, so that takes as long as a wrong password.
_NOBODY = hash_password(secrets.token_hex())


def sign_in(db: sqlite3.Connection, username: str, password: str) -> int | None:
    row = db.execute(
        "SELECT id, password_hash FROM readers WHERE username = ?", (username,)
    ).fetchone()
    ok = check_password(password[:MAX_PASSWORD], row["password_hash"] if row else _NOBODY)
    return row["id"] if row and ok else None


def _device_mark(password_hash: str) -> str:
    return hmac.new(password_hash.encode(), b"signed in here before", hashlib.sha256).hexdigest()


def device_mark(db: sqlite3.Connection, reader_id: int) -> str:
    """Kept by a device after it signs out, to show that this reader has used it.

    It opens nothing by itself, and stops counting when the password changes.
    """
    row = db.execute("SELECT password_hash FROM readers WHERE id = ?", (reader_id,)).fetchone()
    return _device_mark(row["password_hash"])


def knows_device(db: sqlite3.Connection, username: str, mark: str) -> bool:
    row = db.execute("SELECT password_hash FROM readers WHERE username = ?", (username,)).fetchone()
    return row is not None and hmac.compare_digest(
        _device_mark(row["password_hash"]).encode(), mark.encode()
    )


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: sqlite3.Connection, reader_id: int) -> str:
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    db.execute(
        "INSERT INTO sessions VALUES (?, ?, ?)", (_digest(token), reader_id, now + SESSION_SECONDS)
    )
    db.commit()
    return token


def reader_for(db: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT readers.id, username, display_name, is_owner, shows_activity FROM sessions "
        "JOIN readers ON readers.id = reader_id WHERE token_hash = ? AND expires_at > ?",
        (_digest(token), int(time.time())),
    ).fetchone()


def end_session(db: sqlite3.Connection, token: str) -> None:
    db.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))
    db.commit()


def set_password(db: sqlite3.Connection, reader_id: int, password: str) -> None:
    """Change a password and sign the reader out everywhere."""
    hashed = hash_password(password)
    db.execute("UPDATE readers SET password_hash = ? WHERE id = ?", (hashed, reader_id))
    db.execute("DELETE FROM sessions WHERE reader_id = ?", (reader_id,))
    db.commit()


def create_invite(db: sqlite3.Connection, makes_owner: bool = False) -> str:
    code = secrets.token_urlsafe(18)
    db.execute(
        "INSERT INTO invites (code, makes_owner, expires_at) VALUES (?, ?, ?)",
        (code, makes_owner, int(time.time()) + INVITE_SECONDS),
    )
    db.commit()
    return code


def open_invite(db: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM invites WHERE code = ? AND used_at IS NULL AND expires_at > ?",
        (code, int(time.time())),
    ).fetchone()


def first_run_invite(db: sqlite3.Connection) -> str | None:
    """The code that creates the owner's account, while nobody has one."""
    if db.execute("SELECT 1 FROM readers").fetchone():
        return None
    row = db.execute(
        "SELECT code FROM invites WHERE makes_owner AND used_at IS NULL AND expires_at > ?",
        (int(time.time()) + 3600,),
    ).fetchone()
    return row["code"] if row else create_invite(db, makes_owner=True)


def join(
    db: sqlite3.Connection, code: str, username: str, display_name: str, password: str
) -> int | None:
    """Spend an invite on a new account. None if the invite is no longer good."""
    hashed = hash_password(password)
    now = int(time.time())
    with db:
        # Claiming the invite first means two people cannot both use it.
        claimed = db.execute(
            "UPDATE invites SET used_at = ? WHERE code = ? AND used_at IS NULL "
            "AND expires_at > ? RETURNING makes_owner",
            (now, code, now),
        ).fetchone()
        if not claimed:
            return None
        reader_id = db.execute(
            "INSERT INTO readers (username, display_name, password_hash, is_owner) "
            "VALUES (?, ?, ?, ?)",
            (username, display_name, hashed, claimed["makes_owner"]),
        ).lastrowid
        db.execute("UPDATE invites SET used_by = ? WHERE code = ?", (reader_id, code))
    return reader_id


class AttemptLimit:
    """At most `limit` failed attempts for each name in `window` seconds."""

    def __init__(self, limit: int = 8, window: int = 900):
        self.limit, self.window = limit, window
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def take(self, name: str) -> bool:
        """Count an attempt before it is checked. False when there were too many."""
        name, now = name.casefold()[:64], time.monotonic()
        with self._lock:
            if len(self._attempts) > 10_000:
                self._attempts = {
                    n: a for n, a in self._attempts.items() if now - a[-1] < self.window
                }
            recent = [t for t in self._attempts.get(name, []) if now - t < self.window]
            if len(recent) >= self.limit:
                return False
            self._attempts[name] = [*recent, now]
            return True

    def clear(self, name: str) -> None:
        with self._lock:
            self._attempts.pop(name.casefold()[:64], None)


def network(address: str) -> str:
    """The part of an address that one visitor can't easily change."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    # A home or phone line gets a whole /64 of IPv6 addresses to pick from.
    return str(ipaddress.ip_network((ip, 64), strict=False))


class SignInLimit:
    """Slows down password guessing without letting a stranger lock a reader out.

    Failures count against the address they came from. A username also has a total,
    against guesses spread over many addresses. Devices the reader has used before
    have their own count, which nobody else's failures can fill.
    """

    def __init__(self):
        self._own = AttemptLimit()
        self._address = AttemptLimit(limit=30)
        self._pair = AttemptLimit()
        self._username = AttemptLimit(limit=100)

    def take(self, username: str, address: str, known_device: bool) -> bool:
        if known_device:
            return self._own.take(username)
        where = network(address)
        # In this order, one blocked address can't go on to use up the username's total.
        return (
            (not where or self._address.take(where))
            and self._pair.take(f"{where} {username}")
            and self._username.take(username)
        )

    def clear(self, username: str, address: str, known_device: bool) -> None:
        if known_device:
            self._own.clear(username)
        else:
            self._pair.clear(f"{network(address)} {username}")
