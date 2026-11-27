# -*- coding: utf-8 -*-
"""登录用户：对话 / 记忆 / 导入游客数据。"""

from __future__ import annotations

import json
import logging
import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from auth.deps import get_current_user
from db import repo_conversations as conv_repo
from db import repo_profile as profile_repo
from db import workspace
from db.session import get_connection
from schemas import ConversationBody, ImportBody, MemoryPutBody

router = APIRouter(prefix="/api/me", tags=["me"])
logger = logging.getLogger(__name__)
_REVISION_TAG = re.compile(r'"(0|[1-9][0-9]{0,18})"')
_MUTATION_KEY = re.compile(r"[!-~]{1,255}")


def _workspace_headers(response: Response, revision: int) -> None:
    response.headers["ETag"] = f'"{revision}"'
    response.headers["Cache-Control"] = "no-store"


async def _mutation(request: Request) -> workspace.Mutation:
    tags = request.headers.getlist("if-match")
    keys = request.headers.getlist("idempotency-key")
    if not tags or not keys:
        raise HTTPException(428, {
            "code": "MUTATION_HEADERS_REQUIRED",
            "message": "同步请求需要 If-Match 和 Idempotency-Key，请刷新页面。",
        })
    tag = _REVISION_TAG.fullmatch(tags[0])
    if (len(tags) != 1 or len(keys) != 1 or not tag
            or "," in keys[0] or not _MUTATION_KEY.fullmatch(keys[0])
            or int(tag[1]) > 2**63 - 1):
        raise HTTPException(400, {
            "code": "INVALID_MUTATION_HEADERS", "message": "同步请求头格式有误。",
        })
    try:
        body = await request.json() if await request.body() else None
    except ValueError:
        raise HTTPException(400, {
            "code": "INVALID_REQUEST", "message": "请求包含无效的 JSON 数据。",
        }) from None
    try:
        return workspace.Mutation.from_request(
            keys[0], int(tag[1]), request.method, request.url.path, body
        )
    except workspace.WorkspaceError as exc:
        raise HTTPException(exc.status, exc.detail) from None


def _write(response: Response, user: dict, mutation: workspace.Mutation, operation) -> dict:
    try:
        result = workspace.apply_mutation(user["id"], mutation, operation)
    except workspace.WorkspaceError as exc:
        raise HTTPException(exc.status, exc.detail) from None
    except sqlite3.Error as exc:
        logger.error("Workspace mutation failed (%s)", type(exc).__name__)
        primary_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        if primary_code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise HTTPException(503, {
                "code": "WORKSPACE_UNAVAILABLE", "message": "云端同步暂不可用，请重试。",
            }) from None
        raise HTTPException(500, {
            "code": "WORKSPACE_WRITE_FAILED", "message": "云端保存失败，本次变更未提交。",
        }) from None
    _workspace_headers(response, result["workspace_revision"])
    return result


@router.get("/workspace")
def get_workspace(response: Response, user: dict = Depends(get_current_user)):
    snapshot = workspace.get_snapshot(user["id"])
    _workspace_headers(response, snapshot["workspace_revision"])
    return snapshot


# ── 个人形象（显示名 + 预设头像）──────────────────────


class ProfileBody(BaseModel):
    display_name: str | None = None
    avatar_id: int | None = None


@router.get("/profile")
def get_profile(user: dict = Depends(get_current_user)):
    prof = profile_repo.get_profile(user["id"])
    if not prof:
        raise HTTPException(404, "用户不存在")
    return prof


@router.put("/profile")
def put_profile(body: ProfileBody, user: dict = Depends(get_current_user)):
    try:
        return profile_repo.update_profile(
            user["id"],
            display_name=body.display_name,
            avatar_id=body.avatar_id,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


# ── 对话 ──────────────────────────────────────────────


@router.get("/conversations")
def list_conversations(user: dict = Depends(get_current_user)):
    """全量会话（含 messages），登录后一次 hydrate。"""
    with get_connection() as conn:
        return {"conversations": conv_repo.list_full(conn, user["id"])}


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, user: dict = Depends(get_current_user)):
    with get_connection() as conn:
        row = conv_repo.get_one(conn, user["id"], conv_id)
    if not row:
        raise HTTPException(404, "对话不存在")
    return row


@router.put("/conversations/{conv_id}")
def put_conversation(
    conv_id: str,
    body: ConversationBody,
    response: Response,
    user: dict = Depends(get_current_user),
    mutation: workspace.Mutation = Depends(_mutation),
):
    raw = body.model_dump()

    def save(conn):
        if body.id != conv_id:
            raise workspace.WorkspaceError(400, "INVALID_REQUEST", "会话标识与请求路径不一致。")
        return workspace.save_conversation(conn, user["id"], raw)

    result = _write(response, user, mutation, save)
    return {**workspace.conversation_fields(raw), **result}


@router.delete("/conversations/{conv_id}")
def delete_conversation(
    conv_id: str,
    response: Response,
    user: dict = Depends(get_current_user),
    mutation: workspace.Mutation = Depends(_mutation),
):
    return _write(
        response, user, mutation, lambda conn: workspace.delete_conversation(conn, user["id"], conv_id)
    )


# ── 记忆 ──────────────────────────────────────────────


@router.get("/memory")
def get_memory(user: dict = Depends(get_current_user)):
    with get_connection("read") as conn:
        return workspace.read_memory(conn, user["id"])


@router.put("/memory")
def put_memory(
    body: MemoryPutBody,
    response: Response,
    user: dict = Depends(get_current_user),
    mutation: workspace.Mutation = Depends(_mutation),
):
    items = [item.model_dump() for item in body.items]
    return _write(
        response, user, mutation,
        lambda conn: workspace.save_memory(conn, user["id"], items, body.memory_enabled),
    )


# ── 导入游客数据 ──────────────────────────────────────


@router.post("/import-local")
def import_local(
    body: ImportBody,
    response: Response,
    user: dict = Depends(get_current_user),
    mutation: workspace.Mutation = Depends(_mutation),
):
    def save(conn):
        mode = (body.mode or "merge").lower()
        if mode not in ("merge", "replace"):
            raise workspace.WorkspaceError(400, "INVALID_REQUEST", "导入模式须为 merge 或 replace。")
        return workspace.import_guest(conn, user["id"], body.model_dump(), mode)

    return _write(response, user, mutation, save)
