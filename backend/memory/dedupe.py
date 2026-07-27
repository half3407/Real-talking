# -*- coding: utf-8 -*-
"""
M4：提案与已有记忆的比对过滤（不调大模型、不用向量）。

比对集合（设计约定）：
  - active   → 已记住，防重复申请
  - pending  → 申请单已有，防连点刷卡
  - rejected → 用户忽略过，防反复问询

学习期策略：字面归一化 + SequenceMatcher 相似度。
条数多 / 改写多时再换成向量相似（见学习笔记 §10.6b）。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

# 高于此：视为同一事实 → 丢弃
_DUP_THRESHOLD = 0.82
# active 且落在此区间：不丢弃，标成「建议更新旧条」
_UPDATE_THRESHOLD = 0.62


def _normalize(text: str) -> str:
    """去掉空白与常见标点，小写，便于中文短句比对。"""
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"[，。！？、；：""''\"'（）()\[\]【】…·,.!?;:]", "", t)
    return t


def _ratio(a: str, b: str) -> float:
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    # 一方包含另一方且较短方够长 → 近似同一事实
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) >= 4 and shorter in longer:
        return 0.92
    return SequenceMatcher(None, na, nb).ratio()


def filter_candidates(
    candidates: list[dict[str, Any]],
    existing: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    对模型抽出的候选做 M4。

    candidates / existing 元素至少含：
      fact_text, status（existing）, id（existing，可选）

    返回：
      proposed: 可通过的候选（可能带 action_hint / related_id）
      dropped:  { fact_text, reason, matched_id? }
    """
    # 只拿会参与比对的状态
    pool = [
        e
        for e in existing
        if (e.get("status") or "") in ("active", "pending", "rejected")
        and (e.get("fact_text") or e.get("text") or "").strip()
    ]

    proposed: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    # 本批已通过的也要互相比，避免模型吐两条近义
    batch_accepted: list[str] = []

    for raw in candidates:
        fact = (raw.get("fact_text") or raw.get("text") or "").strip()
        if not fact:
            dropped.append({"fact_text": "", "reason": "invalid"})
            continue

        best_score = 0.0
        best_item: dict | None = None
        for e in pool:
            et = (e.get("fact_text") or e.get("text") or "").strip()
            score = _ratio(fact, et)
            if score > best_score:
                best_score = score
                best_item = e

        # 与本批已通过的去重
        for prev in batch_accepted:
            score = _ratio(fact, prev)
            if score > best_score:
                best_score = score
                best_item = {"status": "pending", "id": "", "fact_text": prev}

        if best_item is not None and best_score >= _DUP_THRESHOLD:
            st = best_item.get("status") or "active"
            reason = {
                "active": "dup_active",
                "pending": "dup_pending",
                "rejected": "dup_rejected",
            }.get(st, "dup_active")
            dropped.append(
                {
                    "fact_text": fact,
                    "reason": reason,
                    "matched_id": best_item.get("id") or "",
                    "score": round(best_score, 3),
                }
            )
            continue

        item = dict(raw)
        item["fact_text"] = fact
        item["action_hint"] = "new"
        item["related_id"] = None

        # 与 active 中等相似 → 提示更新，仍进申请单交给用户
        if (
            best_item is not None
            and best_item.get("status") == "active"
            and best_score >= _UPDATE_THRESHOLD
        ):
            item["action_hint"] = "update"
            item["related_id"] = best_item.get("id") or None

        proposed.append(item)
        batch_accepted.append(fact)

    return proposed, dropped
