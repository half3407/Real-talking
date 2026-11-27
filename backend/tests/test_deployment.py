"""Deployment validation and transport behavior without outgoing connections."""

import json
from functools import partial
from importlib import import_module

import jwt
import pytest
from fastapi.testclient import TestClient
from openai import DefaultAsyncHttpxClient, DefaultHttpxClient

from auth.jwt_util import decode_access_token
from model_client import ModelURLNotAllowed, model_base_url


@pytest.mark.parametrize("secret", [None, "too-short", "rt-dev-secret-change-me-in-production-32b+"])
def test_production_refuses_to_start_before_touching_database(monkeypatch, secret):
    from main import app

    monkeypatch.setenv("RT_ENV", "production")
    if secret is None:
        monkeypatch.delenv("AUTH_SECRET", raising=False)
    else:
        monkeypatch.setenv("AUTH_SECRET", secret)

    def unexpected_db():
        pytest.fail("startup reached the database before validating deployment settings")

    monkeypatch.setattr("main.init_db", unexpected_db)
    with pytest.raises(RuntimeError, match="AUTH_SECRET"), TestClient(app):
        pass


def test_old_default_secret_cannot_sign_development_tokens(client):
    forged = jwt.encode(
        {"sub": "simulated-account"}, "rt-dev-secret-change-me-in-production-32b+", algorithm="HS256"
    )
    assert decode_access_token(forged) is None


def test_explicit_model_options_and_production_https(monkeypatch, client):
    monkeypatch.setenv("RT_MODEL_BASE_URLS", "http://127.0.0.1:11434/v1, https://api.openai.com/v1/")
    assert model_base_url("https://API.DeepSeek.com:443/v1/") == "https://api.deepseek.com/v1"
    assert model_base_url("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434/v1"
    assert model_base_url("https://api.openai.com/v1") == "https://api.openai.com/v1"
    with pytest.raises(ModelURLNotAllowed):
        model_base_url("https://api.openai.com/v1/other")
    monkeypatch.setenv("RT_ENV", "production")
    monkeypatch.setenv("AUTH_SECRET", "simulated-production-secret-for-tests-only")
    from main import app
    with pytest.raises(RuntimeError, match="HTTPS"), TestClient(app):
        pass
    monkeypatch.setenv("RT_MODEL_BASE_URLS", "https://api.openai.com/v1")
    with TestClient(app) as production:
        assert production.get("/api/personas").status_code == 200


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8080/v1",
    "https://api.deepseek.com.evil.invalid/v1",
    "https://api.deepseek.com@evil.invalid/v1",
    "https://api.deepseek.com/v1/../secret",
    "https://api.deepseek.com/v1%2f..%2fsecret",
    "https://api.deepseek.com/v1?key=simulated-private-value",
    "https://api.deepseek.com:8443/v1",
])
def test_both_model_routes_reject_unconfigured_destinations(client, url):
    chat = client.post("/api/chat", json={
        "api_key": "fake-key", "base_url": url, "messages": [{"role": "user", "content": "fake diary"}],
    })
    propose = client.post("/api/memory/propose", json={
        "api_key": "fake-key", "base_url": url, "memory_enabled": True, "user_text": "fake diary",
    })
    for response in (chat, propose):
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "INVALID_REQUEST"
        assert url not in response.text
        assert "fake-key" not in response.text


def _mock_sdk_transport(monkeypatch, sdk_default, handle):
    # OpenAI SDK 2 uses httpx, while SDK 3 uses httpx2.
    http = import_module(sdk_default.__bases__[0].__module__)
    monkeypatch.setattr(
        f"model_client.{sdk_default.__name__.lstrip('_')}",
        partial(sdk_default, transport=http.MockTransport(handle(http))),
    )


def test_real_sdk_streams_from_mock_transport(client, monkeypatch):
    def wire_response(http):
        def handler(request):
            assert str(request.url) == "https://api.deepseek.com/v1/chat/completions"
            assert request.headers["authorization"] == "Bearer fake-model-key"
            payload = json.loads(request.content)
            assert payload["stream"]

            def chunk(content, finish):
                return "data: " + json.dumps({
                    "id": "fake-completion", "object": "chat.completion.chunk", "created": 1,
                    "model": "test-model",
                    "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}],
                }, ensure_ascii=False) + "\n\n"

            body = chunk("真实 SDK，模拟上游", None) + chunk(None, "stop") + "data: [DONE]\n\n"
            return http.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode())
        return handler

    _mock_sdk_transport(monkeypatch, DefaultAsyncHttpxClient, wire_response)
    response = client.post("/api/chat", json={
        "api_key": "fake-model-key", "model": "test-model", "stream_protocol": "sse-v1",
        "messages": [{"role": "user", "content": "fake diary"}],
    })
    assert response.status_code == 200
    assert "真实 SDK，模拟上游" in response.text
    assert 'event: done\ndata: {"status": "complete"}' in response.text


def test_sdk_never_follows_redirects_and_does_not_echo_error_content(client, monkeypatch, caplog):
    mocked_requests = []

    def redirect(http):
        def handler(request):
            mocked_requests.append(str(request.url))
            return http.Response(
                307, headers={"Location": "http://127.0.0.1:9876/internal"},
                text="simulated-private-provider-error",
            )
        return handler

    caplog.set_level("DEBUG")
    _mock_sdk_transport(monkeypatch, DefaultAsyncHttpxClient, redirect)
    _mock_sdk_transport(monkeypatch, DefaultHttpxClient, redirect)
    chat = client.post("/api/chat", json={
        "api_key": "simulated-private-key", "messages": [{"role": "user", "content": "simulated-private-diary"}],
    })
    proposal = client.post("/api/memory/propose", json={
        "api_key": "simulated-private-key", "memory_enabled": True, "user_text": "simulated-private-diary",
    })
    assert chat.status_code == 502
    assert proposal.status_code == 502
    assert proposal.json()["detail"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert proposal.json()["detail"]["retryable"] is True
    assert mocked_requests == [
        "https://api.deepseek.com/v1/chat/completions",
        "https://api.deepseek.com/chat/completions",
    ]
    assert "simulated-private-" not in (chat.text + proposal.text + caplog.text)
