# -*- coding: utf-8 -*-
"""
RAG 全局配置（阶段 A 教学版）

所有可调参数集中在这里，改一处即可影响写库/检索行为。
注意：
  - TOP_K 只用于「检索」，写库时不会用到。
  - CHROMA_DATA_DIR 使用 chroma_data_v2，避免读到旧版脏数据。
"""

import os

# 本文件所在目录 = backend/rag/
RAG_ROOT = os.path.dirname(os.path.abspath(__file__))

# 向量库持久化目录（程序运行后自动生成文件，不要手改里面的二进制）
CHROMA_DATA_DIR = os.path.join(RAG_ROOT, "chroma_data_v2")

# 单一知识库 collection 名（阶段 A 不做 memory 分库）
COLLECTION_NAME = "shared_knowledge"

# 本地 embedding 模型（多语言，含中文；首次运行会下载，约数百 MB）
EMBEDDING_MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"

# 检索时取相似度最高的前 K 条（写库无关）
TOP_K = 3

# 相似度下限：低于此分数的结果丢弃（0~1，越大越严）
# Chroma 在 hnsw:space=cosine 下返回的是「距离」distance，我们会换成 similarity ≈ 1 - distance
SIMILARITY_THRESHOLD = 0.314

# 切块：单块最大字符数（函数内切分，不必手改原文文件）
MAX_CHUNK_SIZE = 200

# 示例知识原文路径（给人看的 markdown，不是向量库）
BACKEND_ROOT = os.path.dirname(RAG_ROOT)
KNOWLEDGE_SEED_PATH = os.path.join(BACKEND_ROOT, "data", "knowledge_seed.md")
