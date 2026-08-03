# -*- coding: utf-8 -*-
"""Memory propose：JSON 解析与候选校验（不调模型）。"""

from memory.propose import _normalize_candidate, _parse_json_array


def test_parse_plain_array():
    raw = '[{"fact_text":"上夜班","source_quote":"我上夜班","category":"work","confidence":0.9}]'
    data = _parse_json_array(raw)
    assert len(data) == 1
    assert data[0]["fact_text"] == "上夜班"


def test_parse_with_code_fence():
    raw = (
        "```json\n"
        '[{"fact_text":"上夜班","source_quote":"我上夜班","category":"work","confidence":0.9}]\n'
        "```"
    )
    data = _parse_json_array(raw)
    assert len(data) == 1


def test_parse_embedded_in_prose():
    raw = '模型说如下：\n[{"fact_text":"在学吉他","confidence":0.8}]\n完'
    data = _parse_json_array(raw)
    assert len(data) == 1


def test_parse_invalid_returns_empty():
    assert _parse_json_array("不是 json") == []
    assert _parse_json_array('{"fact_text":"对象不是数组"}') == []


def test_normalize_ok():
    out = _normalize_candidate(
        {
            "fact_text": "近期上夜班",
            "source_quote": "我最近上夜班",
            "category": "work",
            "confidence": 0.85,
        }
    )
    assert out is not None
    assert out["fact_text"] == "近期上夜班"
    assert out["category"] == "work"
    assert out["confidence"] == 0.85


def test_normalize_accepts_text_alias():
    out = _normalize_candidate({"text": "在学吉他", "confidence": 0.7})
    assert out is not None
    assert out["fact_text"] == "在学吉他"


def test_normalize_drops_empty():
    assert _normalize_candidate({"fact_text": "  "}) is None
    assert _normalize_candidate("not a dict") is None


def test_normalize_drops_low_confidence():
    assert _normalize_candidate({"fact_text": "累", "confidence": 0.1}) is None
    # 边界：0.4 可通过
    out = _normalize_candidate({"fact_text": "单恋困扰", "confidence": 0.4})
    assert out is not None


def test_normalize_truncates_long_fact():
    long = "字" * 200
    out = _normalize_candidate({"fact_text": long, "confidence": 0.8})
    assert out is not None
    assert out["fact_text"].endswith("…")
    # _FACT_MAX=120 + 省略号
    assert len(out["fact_text"]) == 121


def test_normalize_clamps_confidence():
    out = _normalize_candidate({"fact_text": "ok", "confidence": 1.5})
    assert out is not None
    assert out["confidence"] == 1.0

    out2 = _normalize_candidate({"fact_text": "ok", "confidence": "bad"})
    assert out2 is not None
    assert out2["confidence"] == 0.7  # 解析失败默认
