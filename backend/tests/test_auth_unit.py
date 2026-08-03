# -*- coding: utf-8 -*-
"""密码哈希与 JWT 单元测。"""

from auth.jwt_util import create_access_token, decode_access_token
from auth.password import hash_password, verify_password


def test_password_roundtrip():
    h = hash_password("secret123")
    assert h and h != "secret123"
    assert verify_password("secret123", h) is True
    assert verify_password("wrong", h) is False


def test_password_empty_or_bad_hash():
    assert verify_password("x", "") is False
    assert verify_password("x", "not-a-bcrypt") is False


def test_jwt_roundtrip():
    tok = create_access_token("u1", "alice")
    assert isinstance(tok, str)
    payload = decode_access_token(tok)
    assert payload is not None
    assert payload["sub"] == "u1"
    assert payload["username"] == "alice"
    assert "exp" in payload
    assert "iat" in payload


def test_jwt_invalid():
    assert decode_access_token("not.a.jwt") is None
    assert decode_access_token("") is None
