# -*- coding: utf-8 -*-
"""Tool：parse_tool_arguments。"""

from tools.rag_search import parse_tool_arguments


def test_parse_dict_passthrough():
    d = {"query": "睡眠"}
    assert parse_tool_arguments(d) is d


def test_parse_json_string():
    assert parse_tool_arguments('{"query": "压力大"}') == {"query": "压力大"}


def test_parse_empty_string():
    assert parse_tool_arguments("") == {}
    assert parse_tool_arguments(None) == {}  # type: ignore[arg-type]


def test_parse_invalid_json_falls_back_to_query():
    out = parse_tool_arguments("不是json")
    assert out == {"query": "不是json"}
