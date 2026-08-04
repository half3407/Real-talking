# -*- coding: utf-8 -*-
"""
M4：提案与已有记忆的比对过滤（不调大模型）。

比对集合（设计约定）：
  - active   → 已记住，防重复申请
  - pending  → 申请单已有，防连点刷卡
  - rejected → 用户忽略过，防反复问询

相似度（2026-08）：
  - 默认：字面比分 与 向量余弦 取 max（hybrid）
  - 向量复用 memory.vectors 缓存；embedding 不可用时纯字面
  - 字面：归一化 + SequenceMatcher / 子串
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from memory.vectors import get_or_encode_fact_vectors

# 高于此：视为同一事实 → 丢弃（字面 / 向量共用阈值，hybrid 取 max）
_DUP_THRESHOLD = 0.82
# active 且落在此区间：不丢弃，标成「建议更新旧条」
_UPDATE_THRESHOLD = 0.62


def _normalize(text: str) -> str:
    """去掉空白与常见标点，小写，便于中文短句比对。"""
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"[，。！？、；：\"'（）()\[\]【】…·,.!?;:]", "", t)
    return t


def _text_ratio(a: str, b: str) -> float:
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


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    return sum(a[i] * b[i] for i in range(n))


def _fact_text(obj: dict[str, Any]) -> str:
    return (obj.get("fact_text") or obj.get("text") or "").strip()


def _resolve_embedder(use_vectors: bool | None, emb: Any) -> Any:
    if use_vectors is False:
        return None
    if emb is not None:
        return emb
    try:
        from rag import init_rag

        return init_rag()
    except Exception:
        return None


def filter_candidates(
    candidates: list[dict[str, Any]],
    existing: list[dict[str, Any]],
    *,
    use_vectors: bool | None = None,
    emb: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    对模型抽出的候选做 M4。

    candidates / existing 元素至少含：
      fact_text, status（existing）, id（existing，可选）

    use_vectors:
      None  → 尝试加载 Embedder，失败则字面
      True  → 必须用向量（失败则退回字面，不抛）
      False → 仅字面（单测 / 无 GPU 环境）

    返回：
      proposed: 可通过的候选（可能带 action_hint / related_id）
      dropped:  { fact_text, reason, matched_id?, score?, score_via? }
    """
    pool = [
        e
        for e in existing
        if (e.get("status") or "") in ("active", "pending", "rejected")
        and _fact_text(e)
    ]

    embedder = _resolve_embedder(use_vectors, emb)
    vec_mode = "text"
    pool_vecs: list[list[float]] = []
    cand_facts_for_vec: list[dict[str, str]] = []

    if embedder is not None and (pool or candidates):
        try:
            # 池：用稳定 id 缓存
            pool_as_facts = [
                {
                    "id": str(e.get("id") or f"ex_{i}"),
                    "text": _fact_text(e),
                }
                for i, e in enumerate(pool)
            ]
            if pool_as_facts:
                pool_vecs, _ = get_or_encode_fact_vectors(pool_as_facts, embedder)
            else:
                pool_vecs = []
            # 候选：临时 id，避免污染真实 mem id
            cand_facts_for_vec = [
                {
                    "id": f"cand_{i}_{hash(_fact_text(c)) & 0xFFFF:x}",
                    "text": _fact_text(c),
                }
                for i, c in enumerate(candidates)
            ]
            cand_vecs, _ = get_or_encode_fact_vectors(cand_facts_for_vec, embedder)
            vec_mode = "hybrid"
        except Exception:
            embedder = None
            pool_vecs = []
            cand_vecs = []
            vec_mode = "text"
    else:
        cand_vecs = []

    proposed: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    # 本批已通过：text + optional vec
    batch_accepted: list[dict[str, Any]] = []

    for ci, raw in enumerate(candidates):
        fact = _fact_text(raw)
        if not fact:
            dropped.append({"fact_text": "", "reason": "invalid"})
            continue

        c_vec = cand_vecs[ci] if ci < len(cand_vecs) else None

        best_score = 0.0
        best_item: dict | None = None
        best_via = "text"

        for ei, e in enumerate(pool):
            et = _fact_text(e)
            t_score = _text_ratio(fact, et)
            v_score = 0.0
            if c_vec and ei < len(pool_vecs) and pool_vecs[ei]:
                v_score = _cosine(c_vec, pool_vecs[ei])
            score = t_score if v_score <= t_score else v_score
            via = "text" if t_score >= v_score else "vector"
            if score > best_score:
                best_score = score
                best_item = e
                best_via = via

        for prev in batch_accepted:
            t_score = _text_ratio(fact, prev["text"])
            v_score = 0.0
            if c_vec and prev.get("vec"):
                v_score = _cosine(c_vec, prev["vec"])
            score = t_score if v_score <= t_score else v_score
            via = "text" if t_score >= v_score else "vector"
            if score > best_score:
                best_score = score
                best_item = {
                    "status": "pending",
                    "id": "",
                    "fact_text": prev["text"],
                }
                best_via = via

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
                    "score_via": best_via,
                    "m4_mode": vec_mode,
                }
            )
            continue

        item = dict(raw)
        item["fact_text"] = fact
        item["action_hint"] = "new"
        item["related_id"] = None

        if (
            best_item is not None
            and best_item.get("status") == "active"
            and best_score >= _UPDATE_THRESHOLD
        ):
            item["action_hint"] = "update"
            item["related_id"] = best_item.get("id") or None

        proposed.append(item)
        batch_accepted.append({"text": fact, "vec": c_vec})

    return proposed, dropped
