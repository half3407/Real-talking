# -*- coding: utf-8 -*-
"""
Embedder：文本 → 向量，并提供 Chroma 持久化客户端

这是 RAG 的「翻译官」：
  - encode(text) 把人类语言变成浮点向量
  - chroma_client 用来建表/读写 collection

阶段 A 只用本地 sentence-transformers，不需要 DeepSeek key。
首次加载模型会下载，之后走本地缓存。
"""

from __future__ import annotations

import os

from rag import config


class Embedder:
    """
    文本向量化器。

    使用示例：
      emb = Embedder()
      vec = emb.encode("晚上睡不着")
      # vec → [0.02, -0.11, ...] 长度由模型决定（该模型约 384 维）

    chromadb / sentence-transformers 在 __init__ 时才 import，
    便于 HF Space 轻量镜像不装这两包也能启动主站。
    """

    def __init__(self, model_name: str | None = None):
        try:
            import chromadb
            from chromadb.config import Settings
            from sentence_transformers import SentenceTransformer
        except ImportError as e:
            raise RuntimeError(
                "RAG 依赖未安装（chromadb / sentence-transformers）。"
                "本地完整功能请 pip install -r requirements.txt；"
                "Space 轻量镜像可跳过 RAG。"
            ) from e

        name = model_name or config.EMBEDDING_MODEL_NAME
        self._model = SentenceTransformer(name)
        self.model_name = name
        if hasattr(self._model, "get_embedding_dimension"):
            self.dimension = int(self._model.get_embedding_dimension())
        else:
            self.dimension = int(self._model.get_sentence_embedding_dimension())

        os.makedirs(config.CHROMA_DATA_DIR, exist_ok=True)
        self.chroma_client = chromadb.PersistentClient(
            path=config.CHROMA_DATA_DIR,
            settings=Settings(anonymized_telemetry=False),
        )

    def encode(self, text: str) -> list[float]:
        """把单段文本变成一个向量（list[float]）。"""
        text = (text or "").strip()
        if not text:
            # 空文本给零向量，避免模型报错；正常流程不应写入空块
            return [0.0] * self.dimension
        # normalize_embeddings=True 便于用余弦相似度（内积 ≈ 余弦）
        vec = self._model.encode(text, normalize_embeddings=True)
        return vec.tolist()

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        """批量编码，写库多块时更快。"""
        cleaned = [(t or "").strip() or " " for t in texts]
        vecs = self._model.encode(cleaned, normalize_embeddings=True)
        return [v.tolist() for v in vecs]
