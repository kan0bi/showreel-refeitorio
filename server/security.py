"""Palavras-passe (PBKDF2) e sessões assinadas (cookie HttpOnly)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict, deque

from . import config

COOKIE_NAME = "sr_sessao"
_ITERATIONS = 240_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def check_admin(username: str, password: str) -> bool:
    if not config.ADMIN_PASS:
        return False  # sem ADMIN_PASS definido não há acesso à cozinha
    user_ok = hmac.compare_digest(username.strip().encode(), config.ADMIN_USER.encode())
    pass_ok = hmac.compare_digest(password.encode(), config.ADMIN_PASS.encode())
    return user_ok and pass_ok


def check_sysadmin(username: str, password: str) -> bool:
    if not config.SYSADMIN_PASS:
        return False  # sem SYSADMIN_PASS definido não há acesso à Administração
    user_ok = hmac.compare_digest(username.strip().encode(), config.SYSADMIN_USER.encode())
    pass_ok = hmac.compare_digest(password.encode(), config.SYSADMIN_PASS.encode())
    return user_ok and pass_ok


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload: str) -> str:
    mac = hmac.new(config.SECRET_KEY.encode(), payload.encode(), hashlib.sha256).digest()
    return _b64(mac)


def make_token(role: str, user_id: int | None = None) -> str:
    data = {"r": role, "u": user_id, "e": int(time.time()) + config.SESSION_DAYS * 86400}
    payload = _b64(json.dumps(data, separators=(",", ":")).encode())
    return f"{payload}.{_sign(payload)}"


def read_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    payload, signature = token.rsplit(".", 1)
    if not hmac.compare_digest(_sign(payload), signature):
        return None
    try:
        data = json.loads(_unb64(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if data.get("e", 0) < time.time():
        return None
    return data


# Proteção simples contra tentativas repetidas de login (por IP)
_attempts: dict[str, deque] = defaultdict(deque)
_WINDOW = 600
_MAX_FAILS = 10


def too_many_attempts(ip: str) -> bool:
    q = _attempts[ip]
    limit = time.time() - _WINDOW
    while q and q[0] < limit:
        q.popleft()
    return len(q) >= _MAX_FAILS


def register_failure(ip: str) -> None:
    _attempts[ip].append(time.time())


def clear_failures(ip: str) -> None:
    _attempts.pop(ip, None)
