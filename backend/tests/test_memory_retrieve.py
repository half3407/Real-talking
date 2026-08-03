# -*- coding: utf-8 -*-
"""Memory 读路径选取：全量 / 无 query 多样性 / 空列表。"""

import random

from memory.retrieve import (
    DIVERSITY_K,
    FULL_INJECT_MAX,
    MAX_INJECT_TOTAL,
    RELATED_TOP_K,
    select_memory_facts_for_prompt,
)


def test_empty_facts():
    selected, debug = select_memory_facts_for_prompt(None)
    assert selected == []
    assert debug["mode"] == "empty"
    assert debug["pool_size"] == 0


def test_full_inject_when_few():
    facts = [{"id": str(i), "text": f"事实{i}"} for i in range(3)]
    selected, debug = select_memory_facts_for_prompt(facts, query="随便")
    assert len(selected) == 3
    assert debug["mode"] == "full"
    assert all(s["pick"] == "all" for s in selected)


def test_full_inject_at_threshold():
    facts = [{"id": str(i), "text": f"事实{i}"} for i in range(FULL_INJECT_MAX)]
    selected, debug = select_memory_facts_for_prompt(facts)
    assert len(selected) == FULL_INJECT_MAX
    assert debug["mode"] == "full"


def test_skips_blank_texts():
    facts = [
        {"id": "1", "text": ""},
        {"id": "2", "text": "  "},
        {"id": "3", "text": "有效"},
    ]
    selected, debug = select_memory_facts_for_prompt(facts)
    assert len(selected) == 1
    assert selected[0]["text"] == "有效"
    assert debug["mode"] == "full"


def test_head_diversity_without_query():
    """条数 > FULL_INJECT_MAX 且无 query：head + diversity。"""
    n = FULL_INJECT_MAX + 5
    facts = [{"id": str(i), "text": f"事实编号{i}条足够长"} for i in range(n)]
    rng = random.Random(0)
    selected, debug = select_memory_facts_for_prompt(facts, query="", rng=rng)
    assert debug["mode"] == "head_diversity"
    assert len(selected) <= MAX_INJECT_TOTAL
    # 至少有 head
    assert any(s["pick"] == "head" for s in selected)
    picks = {s["pick"] for s in selected}
    assert "head" in picks
    # 池子够大时应有 diversity
    assert "diversity" in picks
    assert sum(1 for s in selected if s["pick"] == "head") == RELATED_TOP_K
    assert sum(1 for s in selected if s["pick"] == "diversity") == DIVERSITY_K


def test_head_fallback_when_embed_fails(monkeypatch):
    """有 query 但 embedding 失败 → head_fallback。"""
    n = FULL_INJECT_MAX + 3
    facts = [{"id": str(i), "text": f"事实{i}"} for i in range(n)]

    def boom():
        raise RuntimeError("no embedder in test")

    monkeypatch.setattr("rag.init_rag", boom)
    selected, debug = select_memory_facts_for_prompt(
        facts, query="睡不着", rng=random.Random(1)
    )
    assert debug["mode"] == "head_fallback"
    assert "embed_error" in debug
    assert any(s["pick"] == "head" for s in selected)
