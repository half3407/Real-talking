# -*- coding: utf-8 -*-
"""登录用户 Memory CRUD。"""

from __future__ import annotations

import time
from typing import Any

from db.session import get_connection

_FIELDS = (
    "id",
    "status",
    "fact_text",
    "source_quote",
    "prompt_to_user",
    "category",
    "confidence",
    "origin",
    "action_hint",
    "related_id",
    "segment_hash",
    "created_at",
    "updated_at",
    "resolved_at",
)


def _row_to_item(row) -> dict:
    return {
        "id": row["id"],
        "status": row["status"],
        "fact_text": row["fact_text"] or "",
        "source_quote": row["source_quote"] or "",
        "prompt_to_user": row["prompt_to_user"] or "",
        "category": row["category"] or "",
        "confidence": row["confidence"],
        "origin": row["origin"] or "manual",
        "action_hint": row["action_hint"] or "new",
        "related_id": row["related_id"],
        "segment_hash": row["segment_hash"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


def get_enabled(user_id: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT memory_enabled FROM user_settings WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if not row:
        return False
    return bool(row["memory_enabled"])


def set_enabled(user_id: str, enabled: bool) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO user_settings (user_id, memory_enabled) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET memory_enabled = excluded.memory_enabled",
            (user_id, 1 if enabled else 0),
        )


def list_items(user_id: str) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM memory_items WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [_row_to_item(r) for r in rows]


def replace_all(user_id: str, items: list[dict[str, Any]]) -> int:
    """整表替换（前端 persist 全量）。"""
    now = int(time.time() * 1000)
    with get_connection() as conn:
        conn.execute("DELETE FROM memory_items WHERE user_id = ?", (user_id,))
        n = 0
        for raw in items or []:
            mid = (raw.get("id") or "").strip()
            if not mid:
                continue
            status = (raw.get("status") or "active").strip()
            fact = (raw.get("fact_text") or "").strip()
            conn.execute(
                "INSERT INTO memory_items ("
                "id, user_id, status, fact_text, source_quote, prompt_to_user, "
                "category, confidence, origin, action_hint, related_id, segment_hash, "
                "created_at, updated_at, resolved_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    mid,
                    user_id,
                    status,
                    fact,
                    (raw.get("source_quote") or "")[:500],
                    raw.get("prompt_to_user") or "",
                    raw.get("category") or "",
                    raw.get("confidence"),
                    raw.get("origin") or "manual",
                    raw.get("action_hint") or "new",
                    raw.get("related_id"),
                    raw.get("segment_hash"),
                    int(raw.get("created_at") or now),
                    int(raw.get("updated_at") or now),
                    raw.get("resolved_at"),
                ),
            )
            n += 1
    return n


def merge_import(user_id: str, items: list[dict[str, Any]]) -> int:
    """按 id 合并，updated_at 较大者胜。"""
    existing = {i["id"]: i for i in list_items(user_id)}
    merged = dict(existing)
    n = 0
    for raw in items or []:
        mid = (raw.get("id") or "").strip()
        if not mid:
            continue
        old = merged.get(mid)
        new_ts = int(raw.get("updated_at") or 0)
        if old and int(old.get("updated_at") or 0) > new_ts:
            continue
        merged[mid] = {
            **raw,
            "id": mid,
            "status": raw.get("status") or "active",
            "fact_text": raw.get("fact_text") or "",
        }
        n += 1
    replace_all(user_id, list(merged.values()))
    return n
