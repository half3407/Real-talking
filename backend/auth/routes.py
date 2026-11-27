# -*- coding: utf-8 -*-
"""注册 / 登录 / me。"""

from __future__ import annotations

import re
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from auth.deps import get_current_user
from auth.jwt_util import create_access_token
from auth.password import hash_password, verify_password
from db import get_connection
from db import repo_profile as profile_repo

router = APIRouter(prefix="/api/auth", tags=["auth"])

_USER_RE = re.compile(r"^[a-zA-Z0-9_]{3,32}$")


class AuthBody(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)


def _token_response(user_id: str, username: str) -> dict:
    prof = profile_repo.get_profile(user_id) or {
        "id": user_id,
        "username": username,
        "display_name": username,
        "avatar_id": 1,
    }
    return {
        "access_token": create_access_token(user_id, username),
        "token_type": "bearer",
        "user": prof,
    }


@router.post("/register")
def register(body: AuthBody):
    username = (body.username or "").strip()
    password = body.password or ""
    if not _USER_RE.match(username):
        raise HTTPException(
            status_code=400,
            detail="用户名须为 3–32 位字母/数字/下划线",
        )
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="密码至少 6 位")
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="密码的 UTF-8 编码最长为 72 字节")

    uid = "u_" + uuid.uuid4().hex[:16]
    now = int(time.time() * 1000)
    pw_hash = hash_password(password)

    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO users "
                "(id, username, password_hash, display_name, avatar_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (uid, username, pw_hash, username, now, now),
            )
            conn.execute(
                "INSERT INTO user_settings (user_id, memory_enabled) VALUES (?, 0)",
                (uid,),
            )
    except Exception as e:
        if "UNIQUE" in str(e).upper():
            raise HTTPException(status_code=409, detail="用户名已被占用")
        raise HTTPException(status_code=500, detail="注册失败")

    return _token_response(uid, username)


@router.post("/login")
def login(body: AuthBody):
    username = (body.username or "").strip()
    password = body.password or ""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )
    return _token_response(row["id"], row["username"])


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    """返回含 display_name / avatar_id 的资料。"""
    prof = profile_repo.get_profile(user["id"])
    if not prof:
        raise HTTPException(status_code=404, detail="用户不存在")
    return prof
