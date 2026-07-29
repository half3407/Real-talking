# -*- coding: utf-8 -*-
"""用户形象：显示名 + 预设像素头像 id。"""

from __future__ import annotations

import time

from db.session import get_connection

AVATAR_MIN = 1
AVATAR_MAX = 30
DISPLAY_NAME_MAX = 24


def _clamp_avatar(aid: int | None) -> int:
    try:
        n = int(aid if aid is not None else 1)
    except (TypeError, ValueError):
        n = 1
    if n < AVATAR_MIN:
        n = AVATAR_MIN
    if n > AVATAR_MAX:
        n = AVATAR_MAX
    return n


def get_profile(user_id: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, avatar_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if not row:
        return None
    name = (row["display_name"] or "").strip() or row["username"]
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": name,
        "avatar_id": _clamp_avatar(row["avatar_id"]),
    }


def update_profile(
    user_id: str,
    *,
    display_name: str | None = None,
    avatar_id: int | None = None,
) -> dict:
    prof = get_profile(user_id)
    if not prof:
        raise ValueError("user not found")

    new_name = prof["display_name"]
    new_avatar = prof["avatar_id"]

    if display_name is not None:
        new_name = (display_name or "").strip()
        if not new_name:
            new_name = prof["username"]
        if len(new_name) > DISPLAY_NAME_MAX:
            new_name = new_name[:DISPLAY_NAME_MAX]

    if avatar_id is not None:
        new_avatar = _clamp_avatar(avatar_id)

    now = int(time.time() * 1000)
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET display_name = ?, avatar_id = ?, updated_at = ? "
            "WHERE id = ?",
            (new_name, new_avatar, now, user_id),
        )
    return get_profile(user_id)
