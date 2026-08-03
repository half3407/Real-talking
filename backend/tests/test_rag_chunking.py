# -*- coding: utf-8 -*-
"""RAG 文本切块。"""

from rag.chunking import split_text


def test_empty():
    assert split_text("") == []
    assert split_text("   ") == []


def test_short_paragraph_single_chunk():
    chunks = split_text("这是一句短正文。", max_size=200)
    assert len(chunks) == 1
    assert "短正文" in chunks[0]


def test_skips_markdown_headers_and_blockquotes():
    text = "# 标题\n> 说明注释\n这是正文第一段。\n\n第二段也保留。"
    chunks = split_text(text, max_size=200)
    assert all(not c.startswith("#") for c in chunks)
    assert all(not c.startswith(">") for c in chunks)
    joined = "".join(chunks)
    assert "正文" in joined
    assert "第二段" in joined


def test_respects_max_size():
    # 多句，强制小窗口
    text = "。".join([f"句子{i}内容" for i in range(20)]) + "。"
    chunks = split_text(text, max_size=30)
    assert chunks
    assert all(len(c) <= 30 for c in chunks)


def test_hard_split_long_sentence_without_delimiters():
    text = "字" * 50
    chunks = split_text(text, max_size=20)
    assert chunks
    assert all(len(c) <= 20 for c in chunks)
    assert "".join(chunks) == text


def test_keeps_sentence_delimiters():
    chunks = split_text("你好。世界！", max_size=200)
    assert len(chunks) == 1
    assert "。" in chunks[0] or chunks[0].startswith("你好")
