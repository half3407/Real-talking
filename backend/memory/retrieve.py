# -*- coding: utf-8 -*-
"""
Memory 读路径：从 active 事实列表里选出本轮要进 system 的子集。

设计（与知识库 search_knowledge 不同）：
  - 知识库：可选 FC tool，漏搜可接受
  - Memory：希望「常有一点用户画像」，且尽量支持「表面不相关的联想」
    （用户说空虚 → 提起「你之前在研究的小东西」）

策略（混合，非强制整库、也非纯 tool）：
  1) 条数 ≤ FULL_INJECT_MAX → 全量注入（短列表 token 便宜，联想最好）
  2) 条数更多 →
       a) 用向量：query（本段用户话）Top-K 语义相关
       b) 再从剩余里随机抽 DIVERSITY_K 条（横向火花，不保证与 query 相似）
  3) 无 query 时：取列表前若干条 + 随机多样性（前端宜把较新的放前面）

不落 Chroma 用户库：事实仍由前端/ SQLite 持有条目；请求带 texts。
>12 语义选取：query 每轮 encode 一次；事实向量走 memory.vectors 缓存
（写入后首次用到时计算，之后命中缓存，避免每轮 encode 全表）。
复用 RAG 的 Embedder（init_rag），与知识库同模型、不同用途。
"""

from __future__ import annotations

import random
from typing import Any

from memory.vectors import get_or_encode_fact_vectors

# —— 可调参数（学习期集中改这里）——
# 不超过此数量：整表注入，最利于「乱入联想」
FULL_INJECT_MAX = 12
# 向量相关最多取几条
RELATED_TOP_K = 6
# 额外随机/多样性几条（给「表面不相关」留名额）
DIVERSITY_K = 3
# system 硬顶（含 related + diversity）
MAX_INJECT_TOTAL = 12
# 单条截断
FACT_MAX_CHARS = 120


def _item_text(item: Any) -> str:
    if isinstance(item, dict):
        return (item.get("text") or item.get("fact_text") or "").strip()
    return (getattr(item, "text", None) or getattr(item, "fact_text", None) or "").strip()


def _item_id(item: Any, index: int) -> str:
    if isinstance(item, dict):
        return str(item.get("id") or f"idx_{index}")
    return str(getattr(item, "id", None) or f"idx_{index}")


def _normalize_facts(memory_facts: list | None) -> list[dict]:
    out: list[dict] = []
    if not memory_facts:
        return out
    for i, raw in enumerate(memory_facts):
        text = _item_text(raw)
        if not text:
            continue
        if len(text) > FACT_MAX_CHARS:
            text = text[:FACT_MAX_CHARS] + "…"
        out.append({"id": _item_id(raw, i), "text": text, "source_index": i})
    return out


def _cosine(a: list[float], b: list[float]) -> float:
    # encode 已 normalize 时内积 ≈ 余弦
    n = min(len(a), len(b))
    return sum(a[i] * b[i] for i in range(n))


def select_memory_facts_for_prompt(
    memory_facts: list | None,
    query: str = "",
    *,
    rng: random.Random | None = None,
) -> tuple[list[dict], dict]:
    """
    选出本轮注入的事实。

    返回：
      selected: [{id, text, pick: "all"|"related"|"diversity"|"head", score?}, ...]
      debug:    模式与计数，便于以后挂调试头
    """
    facts = _normalize_facts(memory_facts)
    debug: dict = {
        "mode": "empty",
        "pool_size": len(facts),
        "selected": 0,
        "query_used": bool((query or "").strip()),
    }
    if not facts:
        return [], debug

    rnd = rng or random.Random()

    # —— 短列表：全量（横向联想成本几乎为零）——
    if len(facts) <= FULL_INJECT_MAX:
        selected = [
            {"id": f["id"], "text": f["text"], "pick": "all", "score": None}
            for f in facts
        ]
        debug["mode"] = "full"
        debug["selected"] = len(selected)
        return selected, debug

    q = (query or "").strip()
    selected: list[dict] = []
    used_ids: set[str] = set()

    # —— 相关：有 query 时向量 Top-K（事实向量走缓存，只 encode query + 未命中条）——
    if q:
        try:
            from rag import init_rag

            emb = init_rag()
            q_vec = emb.encode(q)
            f_vecs, vec_meta = get_or_encode_fact_vectors(facts, emb)
            debug["vec_cache"] = vec_meta
            scored = []
            for f, vec in zip(facts, f_vecs):
                if not vec:
                    continue
                scored.append((_cosine(q_vec, vec), f))
            scored.sort(key=lambda x: x[0], reverse=True)
            for score, f in scored[:RELATED_TOP_K]:
                if len(selected) >= MAX_INJECT_TOTAL:
                    break
                selected.append(
                    {
                        "id": f["id"],
                        "text": f["text"],
                        "pick": "related",
                        "score": round(float(score), 4),
                    }
                )
                used_ids.add(f["id"])
            debug["mode"] = "vector_hybrid"
        except Exception:
            # embedding 失败：退回「列表头部」
            debug["embed_error"] = "EMBEDDING_UNAVAILABLE"
            debug["mode"] = "head_fallback"
            for f in facts[:RELATED_TOP_K]:
                selected.append(
                    {"id": f["id"], "text": f["text"], "pick": "head", "score": None}
                )
                used_ids.add(f["id"])
    else:
        # 无 query：取前若干（默认较新）
        debug["mode"] = "head_diversity"
        for f in facts[:RELATED_TOP_K]:
            selected.append(
                {"id": f["id"], "text": f["text"], "pick": "head", "score": None}
            )
            used_ids.add(f["id"])

    # —— 多样性：剩余池随机抽，给「表面不相关」留名额 ——
    rest = [f for f in facts if f["id"] not in used_ids]
    div_n = min(DIVERSITY_K, MAX_INJECT_TOTAL - len(selected), len(rest))
    if div_n > 0 and rest:
        picks = rnd.sample(rest, div_n)
        for f in picks:
            selected.append(
                {"id": f["id"], "text": f["text"], "pick": "diversity", "score": None}
            )
            used_ids.add(f["id"])

    debug["selected"] = len(selected)
    debug["related"] = sum(1 for s in selected if s["pick"] == "related")
    debug["diversity"] = sum(1 for s in selected if s["pick"] == "diversity")
    return selected, debug
