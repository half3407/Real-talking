# -*- coding: utf-8 -*-
"""
Real Talking 后端入口。

- 游客：chat / propose 无需登录
- 登录：/api/auth/* 、/api/me/* （对话与记忆上云）
"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from auth import routes as auth_routes
from db.session import init_db
from rag import init_rag
from routers import chat as chat_router
from routers import me as me_router
from routers import memory_routes
from routers import personas as personas_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动：建表 + 预热 embedding。"""
    try:
        init_db()
    except Exception as e:
        print(f"[DB] 初始化失败: {e}")
    try:
        init_rag()
    except Exception as e:
        print(f"[RAG] 启动预热失败: {e}")
    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Rag-Debug"],
)

# API 路由（必须在 StaticFiles mount 之前）
app.include_router(personas_router.router)
app.include_router(chat_router.router)
app.include_router(memory_routes.router)
app.include_router(auth_routes.router)
app.include_router(me_router.router)

# 上线：Docker 把 frontend/dist 拷到 static/；本地可回退到 ../frontend/dist
_HERE = os.path.dirname(__file__)
_STATIC_DIR = os.path.join(_HERE, "static")
if not os.path.isdir(_STATIC_DIR):
    _STATIC_DIR = os.path.join(_HERE, "..", "frontend", "dist")
if os.path.isdir(_STATIC_DIR):
    app.mount("/", StaticFiles(directory=_STATIC_DIR, html=True), name="static")
