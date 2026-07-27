# -*- coding: utf-8 -*-
"""Memory HTTP：propose（及以后 /api/me/memory）。"""

from fastapi import APIRouter
from openai import OpenAI

from memory import (
    build_prompt_to_user,
    extract_memory_candidates,
    filter_candidates,
)
from schemas import MemoryProposeRequest

router = APIRouter(tags=["memory"])


@router.post("/api/memory/propose")
def memory_propose(req: MemoryProposeRequest):
    """
    生成本段记忆申请：
      1) 总开关关闭 → 空结果
      2) LLM 抽取候选
      3) M4 与 existing 比对
      4) 模板 prompt_to_user
    服务端不写盘。
    """
    if not req.memory_enabled:
        return {
            "ok": True,
            "proposed": [],
            "dropped": [],
            "segment_hash": req.segment_hash or "",
            "reason": "memory_enabled=false，已跳过抽取",
            "extract_note": "",
        }

    user_text = (req.user_text or "").strip()
    if not user_text:
        return {
            "ok": True,
            "proposed": [],
            "dropped": [],
            "segment_hash": req.segment_hash or "",
            "reason": "user_text 为空（本段没有用户新话可抽）",
            "extract_note": "",
        }

    client = OpenAI(api_key=req.api_key, base_url=req.base_url)
    raw_candidates, extract_note = extract_memory_candidates(
        client, req.model, user_text
    )

    existing = [e.model_dump() for e in req.existing]
    proposed_raw, dropped = filter_candidates(raw_candidates, existing)

    proposed = []
    for c in proposed_raw:
        fact = c.get("fact_text") or ""
        quote = c.get("source_quote") or ""
        proposed.append(
            {
                "fact_text": fact,
                "source_quote": quote,
                "category": c.get("category") or "other",
                "confidence": c.get("confidence"),
                "action_hint": c.get("action_hint") or "new",
                "related_id": c.get("related_id"),
                "prompt_to_user": build_prompt_to_user(quote, fact),
            }
        )

    return {
        "ok": True,
        "proposed": proposed,
        "dropped": dropped,
        "segment_hash": req.segment_hash or "",
        "reason": (
            f"抽取 {len(raw_candidates)} 条 → M4 后通过 {len(proposed)} 条，"
            f"丢弃 {len(dropped)} 条"
        ),
        "extract_note": extract_note,
    }
