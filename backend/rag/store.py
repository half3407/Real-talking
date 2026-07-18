# -*- coding: utf-8 -*-
"""
Store：把文本块写入向量库

写库流程（没有 Top-K）：
  文本块列表 → embedding → collection.add

注意：Top-K 是检索参数，写库时不会出现。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from rag import config
from rag.embedder import Embedder


def get_or_create_collection(embedder: Embedder):
    """
    拿到知识库 collection；不存在则创建。
    使用 cosine 空间，与 normalize 后的向量配合。
    """
    return embedder.chroma_client.get_or_create_collection(
        name=config.COLLECTION_NAME,
        metadata={
            "hnsw:space": "cosine",
            "description": "阶段A共享知识库：示例应对策略等",
        },
    )


def clear_collection(embedder: Embedder) -> None:
    """
    清空并重建 collection（方便 seed 脚本重复导入，避免重复堆数据）。
    阶段 A 演示用；生产环境慎用。
    """
    name = config.COLLECTION_NAME
    try:
        embedder.chroma_client.delete_collection(name)
    except Exception:
        pass
    get_or_create_collection(embedder)


def add_chunks(
    embedder: Embedder,
    chunks: list[str],
    source: str = "seed",
) -> int:
    """
    把多段文本写入知识库。

    参数:
      embedder: 已初始化的 Embedder
      chunks:   已切好的文本块（每块会变成一条向量记录）
      source:   来源标注，写进 metadata，方便以后排查

    返回: 成功写入的条数
    """
    cleaned = [c.strip() for c in chunks if c and c.strip()]
    if not cleaned:
        return 0

    collection = get_or_create_collection(embedder)
    embeddings = embedder.encode_batch(cleaned)
    now = datetime.now(timezone.utc).isoformat()

    ids = [f"know_{uuid.uuid4().hex[:12]}" for _ in cleaned]
    metadatas = [
        {"source": source, "added_at": now, "category": "knowledge"}
        for _ in cleaned
    ]

    collection.add(
        ids=ids,
        documents=cleaned,
        embeddings=embeddings,
        metadatas=metadatas,
    )
    return len(cleaned)
