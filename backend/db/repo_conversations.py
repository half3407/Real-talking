# -*- coding: utf-8 -*-
"""登录用户会话 CRUD（messages 存 JSON）。"""

from __future__ import annotations

import json
import time
from typing import Any

from db.session import get_connection


def list_summaries(user_id: str) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, title, updated_at, created_at FROM conversations "
            "WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "title": r["title"] or "新对话",
            "updatedAt": r["updated_at"],
            "createdAt": r["created_at"],
        }
        for r in rows
    ]


def get_one(user_id: str, conv_id: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, title, updated_at, created_at, messages_json "
            "FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        ).fetchone()
    if not row:
        return None
    try:
        messages = json.loads(row["messages_json"] or "[]")
    except json.JSONDecodeError:
        messages = []
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "updatedAt": row["updated_at"],
        "createdAt": row["created_at"],
        "messages": messages if isinstance(messages, list) else [],
    }


def list_full(user_id: str) -> list[dict]:
    """拉全量（登录后 hydrate 用）。"""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, title, updated_at, created_at, messages_json "
            "FROM conversations WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    out = []
    for row in rows:
        try:
            messages = json.loads(row["messages_json"] or "[]")
        except json.JSONDecodeError:
            messages = []
        out.append(
            {
                "id": row["id"],
                "title": row["title"] or "",
                "updatedAt": row["updated_at"],
                "createdAt": row["created_at"],
                "messages": messages if isinstance(messages, list) else [],
            }
        )
    return out


def upsert(user_id: str, conv: dict[str, Any]) -> dict:
    cid = (conv.get("id") or "").strip()
    if not cid:
        raise ValueError("missing id")
    title = conv.get("title") or ""
    messages = conv.get("messages")
    if not isinstance(messages, list):
        messages = []
    now = int(time.time() * 1000)
    updated = int(conv.get("updatedAt") or conv.get("updated_at") or now)
    created = int(conv.get("createdAt") or conv.get("created_at") or now)
    payload = json.dumps(messages, ensure_ascii=False)

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT id, created_at FROM conversations WHERE id = ? AND user_id = ?",
            (cid, user_id),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ?, messages_json = ? "
                "WHERE id = ? AND user_id = ?",
                (title, updated, payload, cid, user_id),
            )
            created = existing["created_at"]
        else:
            # 禁止占用他人 id
            stolen = conn.execute(
                "SELECT id FROM conversations WHERE id = ?", (cid,)
            ).fetchone()
            if stolen:
                raise PermissionError("conversation id belongs to another user")
            conn.execute(
                "INSERT INTO conversations "
                "(id, user_id, title, updated_at, created_at, messages_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (cid, user_id, title, updated, created, payload),
            )
    return {
        "id": cid,
        "title": title,
        "updatedAt": updated,
        "createdAt": created,
        "messages": messages,
    }


def delete(user_id: str, conv_id: str) -> bool:
    with get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        )
        return cur.rowcount > 0


def replace_all(user_id: str, conversations: list[dict]) -> int:
    """replace 导入：清空后写入。"""
    with get_connection() as conn:
        conn.execute("DELETE FROM conversations WHERE user_id = ?", (user_id,))
    n = 0
    for c in conversations or []:
        try:
            upsert(user_id, c)
            n += 1
        except Exception:
            continue
    return n


def merge_import(user_id: str, conversations: list[dict]) -> int:
    """按 id 合并，updatedAt 较大者胜。"""
    n = 0
    for c in conversations or []:
        cid = (c.get("id") or "").strip()
        if not cid:
            continue
        remote = get_one(user_id, cid)
        local_ts = int(c.get("updatedAt") or c.get("updated_at") or 0)
        if remote and remote.get("updatedAt", 0) > local_ts:
            continue
        try:
            upsert(user_id, c)
            n += 1
        except PermissionError:
            # id 冲突：换新 id 再写
            import uuid

            c = dict(c)
            c["id"] = "c_" + uuid.uuid4().hex[:12]
            upsert(user_id, c)
            n += 1
        except Exception:
            continue
    return n
