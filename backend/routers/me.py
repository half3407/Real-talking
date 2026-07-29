# -*- coding: utf-8 -*-
"""登录用户：对话 / 记忆 / 导入游客数据。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.deps import get_current_user
from db import repo_conversations as conv_repo
from db import repo_memory as mem_repo
from db import repo_profile as profile_repo

router = APIRouter(prefix="/api/me", tags=["me"])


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
    return {"conversations": conv_repo.list_full(user["id"])}


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, user: dict = Depends(get_current_user)):
    row = conv_repo.get_one(user["id"], conv_id)
    if not row:
        raise HTTPException(404, "对话不存在")
    return row


class ConversationBody(BaseModel):
    id: str
    title: str = ""
    messages: list = Field(default_factory=list)
    updatedAt: int | None = None
    createdAt: int | None = None


@router.put("/conversations/{conv_id}")
def put_conversation(
    conv_id: str,
    body: ConversationBody,
    user: dict = Depends(get_current_user),
):
    if body.id != conv_id:
        raise HTTPException(400, "path id 与 body.id 不一致")
    try:
        return conv_repo.upsert(user["id"], body.model_dump())
    except PermissionError:
        raise HTTPException(409, "会话 id 冲突")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str, user: dict = Depends(get_current_user)):
    ok = conv_repo.delete(user["id"], conv_id)
    if not ok:
        raise HTTPException(404, "对话不存在")
    return {"ok": True}


# ── 记忆 ──────────────────────────────────────────────


@router.get("/memory")
def get_memory(user: dict = Depends(get_current_user)):
    return {
        "memory_enabled": mem_repo.get_enabled(user["id"]),
        "items": mem_repo.list_items(user["id"]),
    }


class MemoryPutBody(BaseModel):
    memory_enabled: bool | None = None
    items: list = Field(default_factory=list)


@router.put("/memory")
def put_memory(body: MemoryPutBody, user: dict = Depends(get_current_user)):
    if body.memory_enabled is not None:
        mem_repo.set_enabled(user["id"], body.memory_enabled)
    n = mem_repo.replace_all(user["id"], body.items)
    return {
        "ok": True,
        "count": n,
        "memory_enabled": mem_repo.get_enabled(user["id"]),
    }


# ── 导入游客数据 ──────────────────────────────────────


class ImportBody(BaseModel):
    conversations: list = Field(default_factory=list)
    memory_items: list = Field(default_factory=list)
    memory_enabled: bool | None = None
    mode: str = "merge"  # merge | replace


@router.post("/import-local")
def import_local(body: ImportBody, user: dict = Depends(get_current_user)):
    uid = user["id"]
    mode = (body.mode or "merge").lower()
    if mode not in ("merge", "replace"):
        raise HTTPException(400, "mode 须为 merge 或 replace")

    if mode == "replace":
        n_conv = conv_repo.replace_all(uid, body.conversations)
        n_mem = mem_repo.replace_all(uid, body.memory_items)
    else:
        n_conv = conv_repo.merge_import(uid, body.conversations)
        n_mem = mem_repo.merge_import(uid, body.memory_items)

    if body.memory_enabled is not None:
        mem_repo.set_enabled(uid, body.memory_enabled)

    return {
        "ok": True,
        "mode": mode,
        "conversations_upserted": n_conv,
        "memory_upserted": n_mem,
        "memory_enabled": mem_repo.get_enabled(uid),
    }
