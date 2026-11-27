"""Chat HTTP and disconnect behavior with simulated model streams."""

import base64
import json
from types import SimpleNamespace

import anyio
import httpx
import pytest
from openai import APIStatusError, APITimeoutError


PRIVATE = "simulated-sensitive-upstream-detail"


def _payload(**changes):
    return {
        "messages": [{"role": "user", "content": "模拟私密日记"}],
        "api_key": "simulated-private-key",
        "model": "simulated-model",
        "stream_protocol": "sse-v1",
        **changes,
    }


def _chunk(text=None, calls=None, finish=None):
    delta = SimpleNamespace(content=text, tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish)])


def _tool(index=0, call_id="search_1", name="search_knowledge", arguments='{"query":"睡眠"}'):
    return SimpleNamespace(
        index=index, id=call_id, function=SimpleNamespace(name=name, arguments=arguments)
    )


class FakeStream:
    def __init__(self, *chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            if callable(chunk):
                await chunk()
            else:
                yield chunk

    async def close(self):
        await anyio.sleep(0)
        self.closed = True


class FakeClient:
    def __init__(self, *streams):
        self.streams = iter(streams)
        self.calls = []
        self.closed = False
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        stream = next(self.streams)
        if isinstance(stream, Exception):
            raise stream
        return stream

    async def close(self):
        await anyio.sleep(0)
        self.closed = True


def _fake_model(monkeypatch, *streams):
    fake = FakeClient(*streams)
    monkeypatch.setattr("routers.chat.new_async_model_client", lambda *_: fake)
    return fake


def _events(response):
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.endswith("\n\n")
    events = []
    for frame in response.text.strip().split("\n\n"):
        event, data = frame.splitlines()
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def _debug(response):
    return json.loads(base64.b64decode(response.headers["x-rag-debug"]))


@pytest.mark.parametrize("sse", [True, False])
def test_direct_text_and_sse_use_utf8_and_keep_normal_text(client, monkeypatch, capsys, caplog, sse):
    stream = FakeStream(_chunk(" "), _chunk("你"), _chunk("好\n401"), _chunk("\n\n[出错了:仅示例]"),
                        _chunk(finish="stop"))
    fake = _fake_model(monkeypatch, stream)
    payload = _payload(memory_enabled=True, memory_facts=[{"id": "fact-1", "text": "模拟私密记忆"}])
    if not sse:
        payload.pop("stream_protocol")
    response = client.post("/api/chat", json=payload)
    assert response.status_code == 200
    if sse:
        assert _events(response) == [
            ("delta", {"text": " 你"}), ("delta", {"text": "好\n401"}),
            ("delta", {"text": "\n\n[出错了:仅示例]"}), ("done", {"status": "complete"}),
        ]
    else:
        assert response.headers["content-type"].startswith("text/plain")
        assert response.text == " 你好\n401\n\n[出错了:仅示例]"
    assert fake.calls[0]["stream"] is True
    assert "模拟私密记忆" in fake.calls[0]["messages"][0]["content"]
    debug = _debug(response)
    assert debug["memory_inject"]["selected"][0]["id"] == "fact-1"
    assert debug["mode"] == "no_tool"
    logs = capsys.readouterr()
    for secret in ("模拟私密日记", "模拟私密记忆", payload["api_key"]):
        assert secret not in logs.out + logs.err + caplog.text + json.dumps(debug, ensure_ascii=False)
    assert stream.closed and fake.closed


def test_tool_path_closes_first_stream_and_only_searches_once(client, monkeypatch):
    first = FakeStream(
        _chunk(calls=[_tool(arguments='{"query":"')]),
        _chunk(calls=[_tool(call_id=None, name=None, arguments='模拟私密查询"}'),
                      _tool(index=1, call_id="extra")]),
        _chunk(finish="tool_calls"),
    )
    second = FakeStream(_chunk("根据"), _chunk("资料", finish="stop"))
    searched = []

    def fake_search(query):
        assert first.closed
        searched.append(query)
        return "假资料", [{"score": 0.9, "text": "睡前少刷手机", "source": "fake-seed"}]

    fake = _fake_model(monkeypatch, first, second)
    monkeypatch.setattr("chat_service.run_search_knowledge", fake_search)
    response = client.post("/api/chat", json=_payload())
    assert _events(response) == [
        ("delta", {"text": "根据"}), ("delta", {"text": "资料"}),
        ("done", {"status": "complete"}),
    ]
    debug = _debug(response)
    assert debug["hit_count"] == 1 and debug["hits"][0]["text"] == "睡前少刷手机"
    assert debug["mode"] == "tool_call" and "模拟私密查询" not in json.dumps(debug, ensure_ascii=False)
    assert searched == ["模拟私密查询"]
    assert len(fake.calls) == 2
    assert len([m for m in fake.calls[1]["messages"] if m["role"] == "tool"]) == 2
    assert "tools" not in fake.calls[1] and second.closed and fake.closed


def test_tool_search_failure_degrades_with_safe_debug(client, monkeypatch):
    def fail_search(_):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr("chat_service.run_search_knowledge", fail_search)
    first = FakeStream(_chunk(calls=[_tool()], finish="tool_calls"))
    second = FakeStream(_chunk("继续回答", finish="stop"))
    fake = _fake_model(monkeypatch, first, second)
    response = client.post("/api/chat", json=_payload())
    assert _events(response)[-1] == ("done", {"status": "complete"})
    assert "暂不可用" in _debug(response)["reason"]
    assert PRIVATE not in repr(fake.calls[1]["messages"])


@pytest.mark.parametrize(("status", "expected_status", "code", "retryable"), [
    (401, 401, "API_KEY_REJECTED", False), (403, 403, "API_KEY_REJECTED", False),
    (400, 400, "INVALID_REQUEST", False), (404, 404, "MODEL_NOT_FOUND", False),
    (429, 429, "RATE_LIMITED", True), (500, 502, "UPSTREAM_UNAVAILABLE", True),
    (503, 503, "UPSTREAM_UNAVAILABLE", True), (504, 504, "UPSTREAM_TIMEOUT", True),
])
def test_create_error_is_http_before_stream(client, monkeypatch, caplog, status, expected_status, code, retryable):
    response = httpx.Response(status, request=httpx.Request("POST", "https://mock.invalid"))
    error = APIStatusError(PRIVATE, response=response, body={"detail": PRIVATE})
    fake = _fake_model(monkeypatch, error)
    result = client.post("/api/chat", json=_payload())
    assert result.status_code == expected_status
    detail = result.json()["detail"]
    assert detail["code"] == code and detail["retryable"] is retryable
    assert PRIVATE not in result.text + caplog.text
    assert fake.closed


@pytest.mark.parametrize(("ending", "code"), [
    ("exception", "UPSTREAM_TIMEOUT"),
    ("length", "OUTPUT_LIMIT_REACHED"),
    ("eof", "GENERATION_FAILED"),
])
def test_after_delta_sends_single_error_and_failed_done(client, monkeypatch, caplog, ending, code):
    endings = {
        "exception": [APITimeoutError(request=httpx.Request("POST", f"https://mock.invalid/{PRIVATE}"))],
        "length": [_chunk(finish="length")],
        "eof": [],
    }
    upstream = FakeStream(_chunk("保留下来的部分"), *endings[ending])
    fake = _fake_model(monkeypatch, upstream)
    response = client.post("/api/chat", json=_payload())
    assert response.status_code == 200
    delta, error, done = _events(response)
    assert delta == ("delta", {"text": "保留下来的部分"})
    assert error[0] == "error" and error[1]["code"] == code
    assert done == ("done", {"status": "failed"})
    assert PRIVATE not in response.text + caplog.text
    assert upstream.closed and fake.closed


def test_legacy_stream_has_safe_error_marker(client, monkeypatch):
    fake_status = httpx.Response(401, request=httpx.Request("POST", "https://mock.invalid"))
    upstream = FakeStream(_chunk("已有正文"), APIStatusError(PRIVATE, response=fake_status, body=None))
    _fake_model(monkeypatch, upstream)
    response = client.post("/api/chat", json=_payload(stream_protocol="text-v1"))
    assert response.text == "已有正文\n\n[出错了:Error code: 401. 模型拒绝了当前 API key。]"


@pytest.mark.parametrize(("finish", "expected"), [("stop", "EMPTY_RESPONSE"), ("length", "OUTPUT_LIMIT_REACHED")])
def test_no_text_is_http_error_before_stream(client, monkeypatch, finish, expected):
    upstream = FakeStream(_chunk("  "), _chunk(finish=finish))
    fake = _fake_model(monkeypatch, upstream)
    response = client.post("/api/chat", json=_payload())
    assert response.status_code == 502 and response.json()["detail"]["code"] == expected
    assert upstream.closed and fake.closed


def test_second_round_can_return_http_error_before_headers(client, monkeypatch):
    first = FakeStream(_chunk(calls=[_tool()], finish="tool_calls"))
    monkeypatch.setattr("chat_service.run_search_knowledge", lambda _: ("empty result", []))
    fake = _fake_model(monkeypatch, first, APITimeoutError(request=httpx.Request("POST", "https://mock.invalid")))
    result = client.post("/api/chat", json=_payload())
    assert result.status_code == 504 and result.json()["detail"]["code"] == "UPSTREAM_TIMEOUT"
    assert first.closed and fake.closed


def test_invalid_protocol_or_body_is_structured_and_does_not_echo_input(client):
    response = client.post("/api/chat", json=_payload(stream_protocol=PRIVATE))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_REQUEST"
    assert PRIVATE not in response.text
    response = client.post("/api/chat", json=_payload(messages=[]))
    assert response.status_code == 400
    assert response.json()["detail"]["retryable"] is False


@pytest.mark.parametrize("after_delta", [False, True])
def test_asgi_disconnect_closes_waiting_upstream(client, monkeypatch, after_delta):
    """A real ASGI disconnect can arrive even while upstream has no data to send."""
    from main import app

    async def exercise():
        waiting = anyio.Event()

        async def hang():
            waiting.set()
            await anyio.sleep_forever()

        upstream = FakeStream(*([_chunk("首段")] if after_delta else []), hang)
        fake = _fake_model(monkeypatch, upstream)
        request_body = json.dumps(_payload()).encode()
        initial = True
        sent = []

        async def receive():
            nonlocal initial
            if initial:
                initial = False
                return {"type": "http.request", "body": request_body, "more_body": False}
            await waiting.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "method": "POST", "scheme": "http", "path": "/api/chat",
            "query_string": b"", "headers": [(b"content-type", b"application/json")],
        }
        with anyio.fail_after(3):
            await app(scope, receive, send)
        assert upstream.closed and fake.closed
        if after_delta:
            assert sent[0]["type"] == "http.response.start"
            assert "首段" in sent[1]["body"].decode()
            assert len(sent) == 2
        else:
            assert sent == []

    anyio.run(exercise)
