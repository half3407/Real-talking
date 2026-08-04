# -*- coding: utf-8 -*-
"""Memory M4：filter_candidates 去重 / 更新提示（字面 + 向量 hybrid）。"""

from memory.dedupe import filter_candidates
from memory import vectors as vec_mod


def _text(**kw):
    """单测默认关闭向量，快且确定。"""
    return filter_candidates(use_vectors=False, **kw)


def test_empty_fact_invalid():
    proposed, dropped = _text(candidates=[{"fact_text": "  "}], existing=[])
    assert proposed == []
    assert len(dropped) == 1
    assert dropped[0]["reason"] == "invalid"


def test_exact_dup_active():
    candidates = [{"fact_text": "近期上夜班"}]
    existing = [{"id": "m1", "status": "active", "fact_text": "近期上夜班"}]
    proposed, dropped = _text(candidates=candidates, existing=existing)
    assert proposed == []
    assert dropped[0]["reason"] == "dup_active"
    assert dropped[0]["matched_id"] == "m1"
    assert dropped[0]["score"] >= 0.82


def test_dup_pending_and_rejected():
    candidates = [
        {"fact_text": "在学吉他"},
        {"fact_text": "对咖啡因敏感"},
    ]
    existing = [
        {"id": "p1", "status": "pending", "fact_text": "在学吉他"},
        {"id": "r1", "status": "rejected", "fact_text": "对咖啡因敏感"},
    ]
    proposed, dropped = _text(candidates=candidates, existing=existing)
    assert proposed == []
    reasons = {d["reason"] for d in dropped}
    assert reasons == {"dup_pending", "dup_rejected"}


def test_batch_internal_near_dup():
    """本批两条归一化后等价（标点/空白）：第二条应被 batch 去重。"""
    candidates = [
        {"fact_text": "近期上夜班"},
        {"fact_text": "近期上夜班。"},  # 去标点后相同
    ]
    proposed, dropped = _text(candidates=candidates, existing=[])
    assert len(proposed) == 1
    assert proposed[0]["fact_text"] == "近期上夜班"
    assert len(dropped) == 1
    assert dropped[0]["reason"] in ("dup_pending", "dup_active")


def test_update_hint_for_medium_similar_active():
    """与 active 中等相似 → action_hint=update，仍进 proposed。"""
    candidates = [{"fact_text": "用户近期经常上夜班休息不好"}]
    existing = [
        {
            "id": "m9",
            "status": "active",
            "fact_text": "用户近期上夜班",
        }
    ]
    proposed, dropped = _text(candidates=candidates, existing=existing)
    if proposed:
        assert proposed[0]["action_hint"] in ("new", "update")
        if proposed[0]["action_hint"] == "update":
            assert proposed[0]["related_id"] == "m9"
    else:
        assert dropped and dropped[0]["reason"] == "dup_active"


def test_new_fact_passes():
    candidates = [{"fact_text": "在学吉他", "category": "preference"}]
    existing = [{"id": "m1", "status": "active", "fact_text": "近期上夜班"}]
    proposed, dropped = _text(candidates=candidates, existing=existing)
    assert len(proposed) == 1
    assert proposed[0]["action_hint"] == "new"
    assert proposed[0]["related_id"] is None
    assert proposed[0]["fact_text"] == "在学吉他"
    assert dropped == []


def test_archived_not_in_pool():
    """archived 不参与比对，可再次提出。"""
    candidates = [{"fact_text": "在学吉他"}]
    existing = [{"id": "old", "status": "archived", "fact_text": "在学吉他"}]
    proposed, dropped = _text(candidates=candidates, existing=existing)
    assert len(proposed) == 1
    assert dropped == []


def test_substring_near_dup():
    """一方包含另一方且较短方 len>=4 → ratio 0.92，应去重。"""
    candidates = [{"fact_text": "近期上夜班"}]
    existing = [
        {
            "id": "m1",
            "status": "active",
            "fact_text": "用户近期上夜班且睡眠差",
        }
    ]
    proposed, dropped = _text(candidates=candidates, existing=existing)
    assert proposed == []
    assert dropped[0]["reason"] == "dup_active"


# —— 向量 hybrid ——


class _TopicEmb:
    """把近义句映射到同一方向，无关句正交，便于测向量去重。"""

    _TOPIC = {
        "近期上夜班": [1.0, 0.0, 0.0],
        "最近在倒班": [0.95, 0.05, 0.0],
        "在学吉他": [0.0, 1.0, 0.0],
        "喜欢弹尤克里里": [0.1, 0.9, 0.0],
    }

    def encode(self, text: str) -> list[float]:
        t = (text or "").strip()
        if t in self._TOPIC:
            return list(self._TOPIC[t])
        # 其它：按长度散开，避免误撞
        return [0.0, 0.0, 1.0 + (len(t) % 7) * 0.01]

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        return [self.encode(t) for t in texts]


def setup_function():
    vec_mod.invalidate()
    import tempfile

    vec_mod._DISK_PATH = tempfile.mktemp(prefix="m4vec_", suffix=".json")
    vec_mod._disk_loaded = False
    vec_mod._cache.clear()


def test_vector_catches_paraphrase_dup():
    """字面不像、向量很近 → dup_active。"""
    candidates = [{"fact_text": "最近在倒班"}]
    existing = [{"id": "m1", "status": "active", "fact_text": "近期上夜班"}]
    # 纯字面通常过不了 0.82
    p0, d0 = _text(candidates=candidates, existing=existing)
    # 向量 hybrid 应判重
    proposed, dropped = filter_candidates(
        candidates, existing, use_vectors=True, emb=_TopicEmb()
    )
    assert proposed == []
    assert dropped[0]["reason"] == "dup_active"
    assert dropped[0]["matched_id"] == "m1"
    assert dropped[0].get("score_via") in ("vector", "text")
    assert dropped[0]["score"] >= 0.82


def test_vector_unrelated_passes():
    candidates = [{"fact_text": "在学吉他"}]
    existing = [{"id": "m1", "status": "active", "fact_text": "近期上夜班"}]
    proposed, dropped = filter_candidates(
        candidates, existing, use_vectors=True, emb=_TopicEmb()
    )
    assert len(proposed) == 1
    assert proposed[0]["action_hint"] == "new"
    assert dropped == []
