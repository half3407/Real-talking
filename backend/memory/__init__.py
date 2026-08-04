# -*- coding: utf-8 -*-
"""
Memory 包

P0～P1：format → chat system 注入 active 事实
P3：propose 抽取 + dedupe(M4)；服务端不落盘，前端写 pending

与 knowledge RAG 分离：用户事实绝不写入 chroma / knowledge_seed。
"""

from memory.format import build_memory_system_appendix, build_prompt_to_user
from memory.dedupe import filter_candidates
from memory.propose import extract_memory_candidates
from memory.retrieve import select_memory_facts_for_prompt
from memory.vectors import cache_stats as memory_vector_cache_stats
from memory.vectors import invalidate as invalidate_memory_vectors

__all__ = [
    "build_memory_system_appendix",
    "build_prompt_to_user",
    "filter_candidates",
    "extract_memory_candidates",
    "select_memory_facts_for_prompt",
    "memory_vector_cache_stats",
    "invalidate_memory_vectors",
]
