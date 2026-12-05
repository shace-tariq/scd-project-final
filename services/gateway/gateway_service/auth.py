"""Passwords (PBKDF2) and JWT access tokens for the gateway."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Any

import jwt

ALGO = "HS256"
ITERATIONS = 200_000


def _secret() -> str:
    s = os.environ.get("JWT_SECRET", "")
    if not s:
        if os.environ.get("ENV", "dev") == "prod":
            raise RuntimeError("JWT_SECRET must be set in prod")
        s = "dev-only-secret-change-me-32-bytes!!"
    return s


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ITERATIONS).hex()
    return f"pbkdf2${ITERATIONS}${salt}${dk}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt, dk = stored.split("$")
    except ValueError:
        return False
    got = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iters)).hex()
    return hmac.compare_digest(got, dk)


def issue_token(user_id: str, ttl_s: int = 12 * 3600) -> str:
    now = int(time.time())
    return jwt.encode({"sub": user_id, "iat": now, "exp": now + ttl_s}, _secret(), algorithm=ALGO)


def read_token(token: str) -> str:
    """Return the user id, or raise jwt.InvalidTokenError."""
    claims: dict[str, Any] = jwt.decode(token, _secret(), algorithms=[ALGO])
    return str(claims["sub"])
