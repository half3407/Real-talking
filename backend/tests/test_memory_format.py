# -*- coding: utf-8 -*-
"""Memory 申请单文案与 system 注入附录。"""

from memory.format import build_memory_system_appendix, build_prompt_to_user


def test_prompt_with_quote():
    s = build_prompt_to_user("我最近上夜班睡不着", "近期上夜班")
    assert "上夜班" in s
    assert "我的记忆" in s
    assert "近期上夜班" in s


def test_prompt_without_quote():
    s = build_prompt_to_user("", "在学吉他")
    assert "在学吉他" in s
    assert "我的记忆" in s


def test_prompt_truncates_long_quote():
    q = "啊" * 80
    s = build_prompt_to_user(q, "事实")
    assert "…" in s
    assert len(s) < len(q) + 50


def test_memory_disabled():
    text, meta = build_memory_system_appendix(
        False, [{"id": "1", "text": "上夜班"}]
    )
    assert text == ""
    assert meta["mode"] == "disabled"
    assert meta["enabled"] is False


def test_memory_empty_pool():
    text, meta = build_memory_system_appendix(True, [])
    assert text == ""
    assert meta["enabled"] is True
    assert meta["selected"] == []


def test_memory_injects_full_when_few():
    facts = [
        {"id": "a", "text": "近期上夜班"},
        {"id": "b", "text": "在学吉他"},
    ]
    text, meta = build_memory_system_appendix(True, facts, query="睡不着")
    assert "关于用户的已知事实" in text
    assert "近期上夜班" in text
    assert "在学吉他" in text
    assert meta["mode"] == "full"
    assert len(meta["selected"]) == 2
