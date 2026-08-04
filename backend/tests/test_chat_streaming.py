# -*- coding: utf-8 -*-
"""chat_service 真流式：无 tool 时边出边 yield。"""

from types import SimpleNamespace

from chat_service import run_chat_with_optional_tools


def _chunk(content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(delta=delta)
    return SimpleNamespace(choices=[choice])


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __iter__(self):
        return iter(self._chunks)


class _FakeClient:
    def __init__(self, streams):
        """streams: list of iterators returned by successive create() calls."""
        self._streams = list(streams)
        self.calls = []

    @property
    def chat(self):
        return self

    @property
    def completions(self):
        return self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._streams.pop(0)


def test_no_tool_yields_incrementally():
    """无 tool：多个 content delta 应多次 yield，而不是整段一次。"""
    chunks = [
        _chunk(content="你"),
        _chunk(content="好"),
        _chunk(content="呀"),
    ]
    client = _FakeClient([_FakeStream(chunks)])
    it, debug = run_chat_with_optional_tools(
        client, "m", [{"role": "user", "content": "hi"}]
    )
    parts = list(it)
    assert parts == ["你", "好", "呀"]
    assert debug["mode"] == "no_tool"
    assert client.calls[0].get("stream") is True


def test_tool_path_second_stream():
    tc = SimpleNamespace(
        index=0,
        id="c1",
        function=SimpleNamespace(
            name="search_knowledge",
            arguments='{"query":"睡眠"}',
        ),
    )
    first = [
        _chunk(tool_calls=[tc]),
    ]
    second = [
        _chunk(content="根据"),
        _chunk(content="资料"),
    ]

    client = _FakeClient([_FakeStream(first), _FakeStream(second)])

    # mock search 避免真 Chroma
    import chat_service as cs

    def fake_search(q):
        return "假资料", [{"score": 0.9, "text": "睡前少刷手机", "source": "t"}]

    old = cs.run_search_knowledge
    cs.run_search_knowledge = fake_search
    try:
        it, debug = run_chat_with_optional_tools(
            client, "m", [{"role": "user", "content": "睡不着"}]
        )
        parts = list(it)
    finally:
        cs.run_search_knowledge = old

    assert parts == ["根据", "资料"]
    assert debug["mode"] == "tool_call"
    assert debug["hit_count"] == 1
    assert len(client.calls) == 2
    assert client.calls[1].get("stream") is True
