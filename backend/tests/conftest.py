# -*- coding: utf-8 -*-
"""共享 fixture：临时 SQLite + 跳过 RAG 预热的 TestClient。"""

from __future__ import annotations

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    """
    FastAPI TestClient，使用临时库，不加载 embedding 模型。
    仅用于 auth 等轻量 API 测；chat/RAG 仍用单元测。
    """
    db_path = str(tmp_path / "test_app.db")
    monkeypatch.setenv("RT_DB_PATH", db_path)
    monkeypatch.setenv("RT_ENV", "development")
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    monkeypatch.delenv("RT_MODEL_BASE_URLS", raising=False)

    import db.session as session_mod

    monkeypatch.setattr(session_mod, "DB_PATH", db_path)
    session_mod.init_db()

    # lifespan 会调 init_rag；测试里不下载/加载模型
    monkeypatch.setattr("rag.init_rag", lambda: None)

    import main as main_mod

    monkeypatch.setattr(main_mod, "init_rag", lambda: None)
    monkeypatch.setattr(main_mod, "init_db", lambda: None)

    from fastapi.testclient import TestClient

    with TestClient(main_mod.app) as c:
        yield c
