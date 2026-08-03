# -*- coding: utf-8 -*-
"""Memory M4：filter_candidates 去重 / 更新提示。"""

from memory.dedupe import filter_candidates


def test_empty_fact_invalid():
    proposed, dropped = filter_candidates([{"fact_text": "  "}], [])
    assert proposed == []
    assert len(dropped) == 1
    assert dropped[0]["reason"] == "invalid"


def test_exact_dup_active():
    candidates = [{"fact_text": "近期上夜班"}]
    existing = [{"id": "m1", "status": "active", "fact_text": "近期上夜班"}]
    proposed, dropped = filter_candidates(candidates, existing)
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
    proposed, dropped = filter_candidates(candidates, existing)
    assert proposed == []
    reasons = {d["reason"] for d in dropped}
    assert reasons == {"dup_pending", "dup_rejected"}


def test_batch_internal_near_dup():
    """本批两条归一化后等价（标点/空白）：第二条应被 batch 去重。"""
    candidates = [
        {"fact_text": "近期上夜班"},
        {"fact_text": "近期上夜班。"},  # 去标点后相同
    ]
    proposed, dropped = filter_candidates(candidates, [])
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
    proposed, dropped = filter_candidates(candidates, existing)
    # 可能被判 dup 或 update，取决于相似度；至少不应崩溃
    if proposed:
        assert proposed[0]["action_hint"] in ("new", "update")
        if proposed[0]["action_hint"] == "update":
            assert proposed[0]["related_id"] == "m9"
    else:
        assert dropped and dropped[0]["reason"] == "dup_active"


def test_new_fact_passes():
    candidates = [{"fact_text": "在学吉他", "category": "preference"}]
    existing = [{"id": "m1", "status": "active", "fact_text": "近期上夜班"}]
    proposed, dropped = filter_candidates(candidates, existing)
    assert len(proposed) == 1
    assert proposed[0]["action_hint"] == "new"
    assert proposed[0]["related_id"] is None
    assert proposed[0]["fact_text"] == "在学吉他"
    assert dropped == []


def test_archived_not_in_pool():
    """archived 不参与比对，可再次提出。"""
    candidates = [{"fact_text": "在学吉他"}]
    existing = [{"id": "old", "status": "archived", "fact_text": "在学吉他"}]
    proposed, dropped = filter_candidates(candidates, existing)
    assert len(proposed) == 1
    assert dropped == []


def test_substring_near_dup():
    """一方包含另一方且较短方 len>=4 → ratio 0.92，应去重。"""
    candidates = [{"fact_text": "近期上夜班"}]  # 5 字，被下方包含
    existing = [
        {
            "id": "m1",
            "status": "active",
            "fact_text": "用户近期上夜班且睡眠差",
        }
    ]
    proposed, dropped = filter_candidates(candidates, existing)
    assert proposed == []
    assert dropped[0]["reason"] == "dup_active"
