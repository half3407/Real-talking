# -*- coding: utf-8 -*-
"""JWT 签发与校验。"""

from __future__ import annotations

import os
import time
from typing import Any

import jwt

# 开发默认；生产务必设置环境变量 AUTH_SECRET
_SECRET = os.environ.get(
    "AUTH_SECRET",
    "rt-dev-secret-change-me-in-production-32b+",
)
_ALG = "HS256"
# 7 天
_EXPIRE_SEC = int(os.environ.get("AUTH_TOKEN_DAYS", "7")) * 86400


def create_access_token(user_id: str, username: str) -> str:
    now = int(time.time())
    payload = {
        "sub": user_id,
        "username": username,
        "iat": now,
        "exp": now + _EXPIRE_SEC,
    }
    return jwt.encode(payload, _SECRET, algorithm=_ALG)


def decode_access_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, _SECRET, algorithms=[_ALG])
    except jwt.PyJWTError:
        return None
