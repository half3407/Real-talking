# -*- coding: utf-8 -*-
"""
POST /api/memory/propose 集成测：开关 / 空输入 / mock 抽取。
不调用真实大模型。
"""

from types import SimpleNamespace
from unittest.mock import MagicMock


def test_propose_failed_model_request_can_retry_the_same_segment(client, monkeypatch):
    model_client = MagicMock()
    model_client.__enter__.return_value = model_client
    model_client.chat.completions.create.side_effect = [
        RuntimeError("synthetic upstream failure with secret-fixture"),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="[]"))]),
    ]
    monkeypatch.setattr("routers.memory_routes.new_model_client", lambda *_args: model_client)

    def unexpected_dedupe(*_args):
        raise AssertionError("Empty or failed extraction must skip embedding and deduplication")

    monkeypatch.setattr("routers.memory_routes.filter_candidates", unexpected_dedupe)
    body = {
        "api_key": "fake-key",
        "memory_enabled": True,
        "user_text": "模拟用户原文",
        "segment_hash": "retry-same-segment",
    }
    failed = client.post("/api/memory/propose", json=body)
    assert failed.status_code == 502
    assert failed.json()["detail"] == {
        "code": "UPSTREAM_UNAVAILABLE",
        "message": "记忆提取暂不可用，请重试。",
        "retryable": True,
    }
    assert "secret-fixture" not in failed.text

    retried = client.post("/api/memory/propose", json=body)
    assert retried.status_code == 200
    assert retried.json()["ok"] is True
    assert retried.json()["proposed"] == []
    assert retried.json()["segment_hash"] == body["segment_hash"]
    assert model_client.chat.completions.create.call_count == 2


def test_propose_disabled_skips_llm(client, monkeypatch):
    called = {"n": 0}

    def boom(*_a, **_k):
        called["n"] += 1
        return [], "should not run"

    monkeypatch.setattr(
        "routers.memory_routes.extract_memory_candidates", boom
    )
    r = client.post(
        "/api/memory/propose",
        json={
            "api_key": "fake-key",
            "memory_enabled": False,
            "user_text": "我最近上夜班",
            "segment_hash": "seg1",
            "existing": [],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["proposed"] == []
    assert body["dropped"] == []
    assert body["segment_hash"] == "seg1"
    assert "memory_enabled=false" in body["reason"]
    assert called["n"] == 0


def test_propose_empty_user_text_skips_llm(client, monkeypatch):
    called = {"n": 0}

    def boom(*_a, **_k):
        called["n"] += 1
        return [], "should not run"

    monkeypatch.setattr(
        "routers.memory_routes.extract_memory_candidates", boom
    )
    r = client.post(
        "/api/memory/propose",
        json={
            "api_key": "fake-key",
            "memory_enabled": True,
            "user_text": "   ",
            "segment_hash": "seg2",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["proposed"] == []
    assert "user_text 为空" in body["reason"]
    assert called["n"] == 0


def test_propose_mock_extract_then_m4(client, monkeypatch):
    """mock 抽取两条：一条新、一条与 existing 重复 → M4 丢一条。"""

    def fake_extract(_client, _model, user_text):
        assert "夜班" in user_text
        return [
            {
                "fact_text": "近期上夜班",
                "source_quote": "我上夜班",
                "category": "work",
                "confidence": 0.9,
            },
            {
                "fact_text": "在学吉他",
                "source_quote": "在学吉他",
                "category": "preference",
                "confidence": 0.85,
            },
        ], "mock ok"

    monkeypatch.setattr(
        "routers.memory_routes.extract_memory_candidates", fake_extract
    )
    r = client.post(
        "/api/memory/propose",
        json={
            "api_key": "fake-key",
            "memory_enabled": True,
            "user_text": "我上夜班，还在学吉他",
            "segment_hash": "seg3",
            "existing": [
                {
                    "id": "m1",
                    "status": "active",
                    "fact_text": "近期上夜班",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["segment_hash"] == "seg3"
    assert body["extract_note"] == "mock ok"

    facts = [p["fact_text"] for p in body["proposed"]]
    assert "在学吉他" in facts
    assert "近期上夜班" not in facts  # 被 M4 去重
    assert any(d.get("reason") == "dup_active" for d in body["dropped"])

    guitar = next(p for p in body["proposed"] if p["fact_text"] == "在学吉他")
    assert "我的记忆" in guitar["prompt_to_user"]
    assert guitar["action_hint"] == "new"
