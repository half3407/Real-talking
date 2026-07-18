# -*- coding: utf-8 -*-
"""
Retrieve：向量检索 + Top-K

只有「查」的时候才有 Top-K：
  query 文本 → 1 个向量 → 与库中各块比距离 → 取前 K 名 → 可选阈值过滤

Chroma 在 cosine 空间返回的 distance 越小越相似。
我们展示用 similarity ≈ 1 - distance（归一化向量时近似成立）。
"""

from __future__ import annotations

from rag import config
from rag.embedder import Embedder
from rag.store import get_or_create_collection


def search(
    embedder: Embedder,
    query: str,
    top_k: int | None = None,
    threshold: float | None = None,
) -> list[dict]:
    """
    语义检索知识库。

    参数:
      query:     用户查询（阶段 A 整句一个向量，内部不再切片）
      top_k:     取前几名；默认读 config.TOP_K
      threshold: 相似度下限；默认读 config.SIMILARITY_THRESHOLD

    返回:
      [{ "text": 原文, "score": 相似度0~1, "distance": chroma距离, "source": metadata }, ...]
      按 score 从高到低。
    """
    query = (query or "").strip()
    if not query:
        return []

    k = top_k if top_k is not None else config.TOP_K
    thr = threshold if threshold is not None else config.SIMILARITY_THRESHOLD
    k = max(1, int(k))

    collection = get_or_create_collection(embedder)
    # 库为空时 query 会异常或空结果，先检查数量
    if collection.count() == 0:
        return []

    q_vec = embedder.encode(query)
    raw = collection.query(
        query_embeddings=[q_vec],
        n_results=min(k, collection.count()),  # 不能超过库内总数
        include=["documents", "distances", "metadatas"],
    )

    return _parse_chroma_result(raw, thr)


def _parse_chroma_result(raw: dict, threshold: float) -> list[dict]:
    """把 Chroma 返回结构收成列表，并按阈值过滤。"""
    docs = (raw.get("documents") or [[]])[0]
    dists = (raw.get("distances") or [[]])[0]
    metas = (raw.get("metadatas") or [[]])[0]

    results: list[dict] = []
    for i, doc in enumerate(docs):
        if doc is None:
            continue
        dist = float(dists[i]) if i < len(dists) else 1.0
        # cosine distance → 近似相似度
        score = 1.0 - dist
        if score < threshold:
            continue
        meta = metas[i] if i < len(metas) and metas[i] else {}
        results.append(
            {
                "text": doc,
                "score": round(score, 4),
                "distance": round(dist, 4),
                "source": meta.get("source", ""),
            }
        )
    # 已按距离排序；过滤后保持顺序
    return results
