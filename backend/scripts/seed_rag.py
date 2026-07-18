# -*- coding: utf-8 -*-
"""
将 data/knowledge_seed.md 导入向量库。

用法（在 backend 目录下）:
  python scripts/seed_rag.py

流程: 读文件 → 切块 → embedding → 清空旧库并写入（无 Top-K）
"""

from __future__ import annotations

import os
import sys

# 保证能 import rag（从 backend 作为工作目录运行）
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from rag import config, init_rag, add_texts, get_config_summary
from rag.chunking import split_text


def main() -> None:
    print("=== RAG Seed ===")
    print("配置:", get_config_summary())

    path = config.KNOWLEDGE_SEED_PATH
    if not os.path.isfile(path):
        print(f"找不到 seed 文件: {path}")
        sys.exit(1)

    with open(path, encoding="utf-8") as f:
        raw = f.read()

    # 预览切块结果（真正入库在 add_texts 里还会再切一次，逻辑一致）
    preview = split_text(raw, config.MAX_CHUNK_SIZE)
    print(f"从 seed 预切出 {len(preview)} 块，示例如下：")
    for i, c in enumerate(preview[:5], 1):
        print(f"  [{i}] ({len(c)}字) {c[:60]}…")

    init_rag()
    # clear_first=True：每次 seed 都从空库开始，方便反复试验
    n = add_texts(raw, source="knowledge_seed.md", clear_first=True)
    print(f"完成，共写入 {n} 条。可运行: python scripts/try_search.py \"晚上睡不着\"")


if __name__ == "__main__":
    main()
