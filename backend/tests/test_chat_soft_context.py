# -*- coding: utf-8 -*-
"""chat_service 软上下文与 hit 归一（不调模型）。"""

import base64
import json

from chat_service import (
    build_soft_context_appendix,
    encode_rag_debug_header,
    normalize_hit,
)
from schemas import ChatRequest, RagHit


def test_normalize_hit_dict():
    h = normalize_hit({"score": 0.91, "text": "睡眠卫生", "source": "seed"})
    assert h["score"] == 0.91
    assert h["text"] == "睡眠卫生"
    assert h["source"] == "seed"


def test_normalize_truncates_long_text():
    h = normalize_hit({"score": 0.5, "text": "x" * 500, "source": "a"})
    assert h["text"].endswith("…")
    assert len(h["text"]) == 301  # 300 + …


def test_soft_context_empty():
    req = ChatRequest(messages=[], api_key="k")
    assert build_soft_context_appendix(req) == ""


def test_soft_context_query_and_hits():
    req = ChatRequest(
        messages=[],
        api_key="k",
        rag_query="睡不着",
        rag_hits=[RagHit(score=0.8, text="睡眠卫生建议", source="seed")],
    )
    s = build_soft_context_appendix(req)
    assert "睡不着" in s
    assert "本轮用户新输入摘要" in s
    assert "睡眠卫生建议" in s
    assert "本轮检索缓存" in s


def test_soft_context_truncates_long_query():
    long_q = "问" * 1000
    req = ChatRequest(messages=[], api_key="k", rag_query=long_q)
    s = build_soft_context_appendix(req)
    # 附录里 query 被截到末尾 800 字量级
    assert len(s) < len(long_q) + 100


def test_encode_rag_debug_header_roundtrip():
    info = {"mode": "no_tool", "hit_count": 0}
    headers = encode_rag_debug_header(info)
    assert "X-Rag-Debug" in headers
    raw = base64.b64decode(headers["X-Rag-Debug"])
    assert json.loads(raw.decode("utf-8")) == info
