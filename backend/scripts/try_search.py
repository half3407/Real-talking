# -*- coding: utf-8 -*-
"""
命令行试搜：验证 Top-K 检索（不经过前端、不调聊天大模型）。

用法（在 backend 目录下）:
  python scripts/try_search.py "晚上睡不着"
  python scripts/try_search.py "工作压力好大"
  python scripts/try_search.py "番茄怎么炒"
  python scripts/try_search.py          # 无参数则进入交互输入

注意：请先运行 seed_rag.py 写入数据。
"""

from __future__ import annotations

import os
import sys

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from rag import config, init_rag, search, get_config_summary


def run_query(query: str) -> None:
    print(f"\n查询: {query!r}")
    print(f"TOP_K={config.TOP_K}, 阈值={config.SIMILARITY_THRESHOLD}")
    hits = search(query)
    if not hits:
        print("  （无结果：库空、阈值过高，或语义都不接近）")
        return
    for i, h in enumerate(hits, 1):
        print(f"  --- 第 {i} 名  score={h['score']}  source={h.get('source', '')}")
        print(f"  {h['text'][:200]}{'…' if len(h['text']) > 200 else ''}")


def main() -> None:
    print("=== RAG Try Search ===")
    print("配置:", get_config_summary())
    init_rag()

    if len(sys.argv) > 1:
        # 支持: python try_search.py 晚上 睡不着
        query = " ".join(sys.argv[1:]).strip()
        run_query(query)
        return

    print("进入交互模式，空行退出。")
    while True:
        try:
            q = input("\nquery> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            break
        run_query(q)


if __name__ == "__main__":
    main()
