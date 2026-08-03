# -*- coding: utf-8 -*-
"""
RAG 对外入口（阶段 A）

对外只暴露少量函数，方便脚本和以后 main.py 调用：
  init_rag()           加载模型、准备 collection
  add_texts(texts)     切块并写入（写库，无 Top-K）
  search(query)        检索 Top-K（检索才有 Top-K）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rag import config
from rag.chunking import split_text

if TYPE_CHECKING:
    from rag.embedder import Embedder

# 模块级单例，避免每次 search 都重新加载模型
# 不在 import 时加载 Embedder/chromadb，方便 Space 轻量镜像启动
_embedder: Any = None


def init_rag(force_reload: bool = False):
    """
    初始化 embedding 模型与 Chroma。
    首次调用会较慢（下载/加载模型）；之后复用同一实例。
    依赖未装时会抛 RuntimeError（main 的 lifespan 已捕获）。
    """
    global _embedder
    from rag.embedder import Embedder
    from rag import store as store_mod

    if _embedder is None or force_reload:
        _embedder = Embedder()
        store_mod.get_or_create_collection(_embedder)
    return _embedder


def _require():
    if _embedder is None:
        raise RuntimeError("请先调用 init_rag()。")
    return _embedder


def add_texts(texts: list[str] | str, source: str = "manual", clear_first: bool = False) -> int:
    """
    写入知识库：可传字符串列表，或一大段字符串（会自动切块）。

    clear_first=True 时先清空 collection（seed 脚本常用）。
    """
    from rag import store as store_mod

    emb = _require()
    if clear_first:
        store_mod.clear_collection(emb)

    if isinstance(texts, str):
        chunks = split_text(texts, config.MAX_CHUNK_SIZE)
    else:
        chunks = []
        for t in texts:
            chunks.extend(split_text(t, config.MAX_CHUNK_SIZE))

    return store_mod.add_chunks(emb, chunks, source=source)


def search(query: str, top_k: int | None = None, threshold: float | None = None) -> list[dict]:
    """
    检索：返回 [{text, score, distance, source}, ...]
    top_k 默认 config.TOP_K。
    """
    from rag import retrieve as retrieve_mod

    emb = _require()
    return retrieve_mod.search(emb, query, top_k=top_k, threshold=threshold)


def get_config_summary() -> dict:
    """调试用：打印当前关键配置。"""
    return {
        "model": config.EMBEDDING_MODEL_NAME,
        "collection": config.COLLECTION_NAME,
        "top_k": config.TOP_K,
        "threshold": config.SIMILARITY_THRESHOLD,
        "max_chunk": config.MAX_CHUNK_SIZE,
        "chroma_dir": config.CHROMA_DATA_DIR,
        "seed_path": config.KNOWLEDGE_SEED_PATH,
    }
