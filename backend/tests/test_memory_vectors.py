# -*- coding: utf-8 -*-
"""Memory 事实向量缓存：命中则不再 encode。"""

from memory import vectors as vec_mod
from memory.retrieve import FULL_INJECT_MAX, select_memory_facts_for_prompt


class _FakeEmb:
    def __init__(self):
        self.encode_calls = 0
        self.batch_calls = 0
        self.batch_sizes: list[int] = []

    def encode(self, text: str) -> list[float]:
        self.encode_calls += 1
        # 简单可重复向量
        s = sum(ord(c) for c in (text or "")) % 97
        return [float(s), float(len(text or "")), 1.0]

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        self.batch_calls += 1
        self.batch_sizes.append(len(texts))
        return [self.encode(t) for t in texts]


def setup_function():
    vec_mod.invalidate()
    # 测试不落盘：指到临时路径
    import tempfile

    vec_mod._DISK_PATH = tempfile.mktemp(prefix="mem_vec_", suffix=".json")
    vec_mod._disk_loaded = False
    vec_mod._cache.clear()


def test_cache_hit_skips_reencode():
    emb = _FakeEmb()
    facts = [{"id": f"m{i}", "text": f"事实内容{i}条"} for i in range(5)]
    v1, m1 = vec_mod.get_or_encode_fact_vectors(facts, emb)
    assert m1["misses"] == 5
    assert m1["hits"] == 0
    assert emb.batch_calls == 1
    assert emb.batch_sizes == [5]

    emb2 = _FakeEmb()
    v2, m2 = vec_mod.get_or_encode_fact_vectors(facts, emb2)
    assert m2["hits"] == 5
    assert m2["misses"] == 0
    assert emb2.batch_calls == 0
    assert emb2.encode_calls == 0
    assert v1 == v2


def test_text_change_invalidates():
    emb = _FakeEmb()
    facts = [{"id": "m1", "text": "旧文案"}]
    vec_mod.get_or_encode_fact_vectors(facts, emb)
    facts2 = [{"id": "m1", "text": "新文案完全不同"}]
    emb2 = _FakeEmb()
    _, m = vec_mod.get_or_encode_fact_vectors(facts2, emb2)
    assert m["misses"] == 1
    assert emb2.encode_calls + emb2.batch_calls >= 1


def test_select_uses_cache_on_second_hybrid(monkeypatch):
    """> FULL_INJECT_MAX 时第二次选取不应再 batch 全表。"""
    n = FULL_INJECT_MAX + 5
    facts = [{"id": str(i), "text": f"用户事实编号{i}足够长"} for i in range(n)]
    emb = _FakeEmb()

    class _Wrap:
        def encode(self, text):
            return emb.encode(text)

        def encode_batch(self, texts):
            return emb.encode_batch(texts)

    wrap = _Wrap()
    monkeypatch.setattr("rag.init_rag", lambda: wrap)

    # 第一次：全表 miss
    select_memory_facts_for_prompt(facts, query="睡不着", rng=__import__("random").Random(0))
    first_batches = list(emb.batch_sizes)
    assert sum(first_batches) >= n

    # 第二次：事实应全命中缓存，只 encode query
    emb.batch_calls = 0
    emb.batch_sizes.clear()
    emb.encode_calls = 0
    _, debug = select_memory_facts_for_prompt(
        facts, query="睡不着", rng=__import__("random").Random(0)
    )
    assert debug["mode"] == "vector_hybrid"
    assert emb.batch_calls == 0
    assert emb.encode_calls == 1  # 仅 query
    assert debug.get("vec_cache", {}).get("hits") == n
    assert debug.get("vec_cache", {}).get("misses") == 0
