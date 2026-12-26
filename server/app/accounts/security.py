"""Passwords, email codes and login tokens."""

from hashlib import sha256
from pathlib import Path
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

_hasher = PasswordHasher()
_common = frozenset((Path(__file__).parent / "common_passwords.txt").read_text("utf-8").split())


def make_hash(secret: str) -> str:
    """A slow, one-way hash for passwords and codes. The same input gives a new hash each time."""
    return _hasher.hash(secret)


def matches(secret: str, saved_hash: str) -> bool:
    try:
        return _hasher.verify(saved_hash, secret)
    except VerifyMismatchError:
        return False


# Checked when there is no real hash, so a missing account takes as long as a wrong password.
_nobodys_hash = make_hash(secrets.token_urlsafe(32))


def password_is_right(password: str, saved_hash: str | None) -> bool:
    return matches(password, saved_hash or _nobodys_hash) and saved_hash is not None


def is_too_common(password: str) -> bool:
    lowered = password.lower()
    return lowered in _common or len(set(lowered)) < 4


def new_code() -> str:
    """Six random digits, such as 048213."""
    return f"{secrets.randbelow(1_000_000):06}"


def new_token() -> tuple[str, str]:
    """A login token for the app, and the hash of it for the database.

    The token is long and random, so nobody can guess it and a fast hash is enough.
    """
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return sha256(token.encode()).hexdigest()
