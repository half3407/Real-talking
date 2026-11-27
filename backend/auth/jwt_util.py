# -*- coding: utf-8 -*-
"""JWT 签发与校验。"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

import jwt

_DEVELOPMENT_SECRET = secrets.token_urlsafe(48)
_OLD_DEVELOPMENT_SECRET = "rt-dev-secret-change-me-in-production-32b+"
_ALG = "HS256"
# 7 天
_EXPIRE_SEC = int(os.environ.get("AUTH_TOKEN_DAYS", "7")) * 86400


def auth_secret() -> str:
    secret = os.environ.get("AUTH_SECRET")
    if secret is None and os.environ.get("RT_ENV", "development") == "development":
        return _DEVELOPMENT_SECRET
    if (not secret or len(secret.encode("utf-8")) < 32 or secret != secret.strip()
            or secret == _OLD_DEVELOPMENT_SECRET or len(set(secret)) == 1):
        raise RuntimeError("AUTH_SECRET must be a random secret of at least 32 bytes.")
    return secret


def create_access_token(user_id: str, username: str) -> str:
    now = int(time.time())
    payload = {
        "sub": user_id,
        "username": username,
        "iat": now,
        "exp": now + _EXPIRE_SEC,
    }
    return jwt.encode(payload, auth_secret(), algorithm=_ALG)


def decode_access_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, auth_secret(), algorithms=[_ALG])
    except jwt.PyJWTError:
        return None
