# -*- coding: utf-8 -*-
"""注册 / 登录 API 轻量集成（临时 SQLite，无 RAG）。"""


def test_register_login_and_me(client):
    r = client.post(
        "/api/auth/register",
        json={"username": "tester_01", "password": "pass1234"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "bearer"
    token = body["access_token"]
    assert token
    assert body["user"]["username"] == "tester_01"

    # 重复注册
    r2 = client.post(
        "/api/auth/register",
        json={"username": "tester_01", "password": "pass1234"},
    )
    assert r2.status_code == 409

    # 登录
    r3 = client.post(
        "/api/auth/login",
        json={"username": "tester_01", "password": "pass1234"},
    )
    assert r3.status_code == 200
    token2 = r3.json()["access_token"]

    # 错密码
    r4 = client.post(
        "/api/auth/login",
        json={"username": "tester_01", "password": "wrong999"},
    )
    assert r4.status_code in (401, 400)

    # /api/me/profile 需登录（路径以实际路由为准）
    no_auth = client.get("/api/me/profile")
    assert no_auth.status_code in (401, 403)

    ok = client.get(
        "/api/me/profile",
        headers={"Authorization": f"Bearer {token2}"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["username"] == "tester_01"


def test_register_validation(client):
    # 过短用户名：Pydantic min_length → 422；业务正则也会 400
    bad_user = client.post(
        "/api/auth/register",
        json={"username": "ab", "password": "pass1234"},
    )
    assert bad_user.status_code in (400, 422)

    # 非法字符走业务校验 400；过短密码可能 422 或 400
    bad_chars = client.post(
        "/api/auth/register",
        json={"username": "bad-name!", "password": "pass1234"},
    )
    assert bad_chars.status_code in (400, 422)

    bad_pw = client.post(
        "/api/auth/register",
        json={"username": "valid_user", "password": "123"},
    )
    assert bad_pw.status_code in (400, 422)


def test_personas_public(client):
    r = client.get("/api/personas")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert len(data) >= 6
    assert "id" in data[0]
    ids = {p["id"] for p in data}
    assert "goutou" in ids
    assert "gentle" in ids
