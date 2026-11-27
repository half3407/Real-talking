# -*- coding: utf-8 -*-
"""
Real Talking 后端入口。

- 游客：chat / propose 无需登录
- 登录：/api/auth/* 、/api/me/* （对话与记忆上云）
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from auth import routes as auth_routes
from auth.jwt_util import auth_secret
from db.session import init_db
from memory.vectors import invalidate
from model_client import configured_model_urls
from rag import init_rag
from routers import chat as chat_router
from routers import me as me_router
from routers import memory_routes
from routers import personas as personas_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动：建表 + 预热 embedding。"""
    mode = os.environ.get("RT_ENV", "development")
    if mode not in ("development", "production"):
        raise RuntimeError("RT_ENV must be development or production.")
    auth_secret()
    configured_model_urls(mode == "production")
    try:
        init_db()
    except Exception:
        raise RuntimeError("SQLite workspace initialization failed.") from None
    if os.environ.get("RT_LIGHT_RAG") != "1":
        try:
            init_rag()
        except Exception:
            logger.warning("Knowledge base warm-up unavailable")
    try:
        yield
    finally:
        invalidate()


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["ETag", "X-Rag-Debug"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    path = request.url.path
    if path in ("/api/chat", "/api/memory/propose"):
        detail = {"code": "INVALID_REQUEST", "message": "请求参数有误。", "retryable": False}
    elif path.startswith("/api/me/") and path != "/api/me/profile":
        detail = {"code": "INVALID_REQUEST", "message": "同步数据格式有误。"}
    else:
        detail = [
            {"loc": error["loc"], "type": error["type"], "msg": "请求参数有误。"}
            for error in exc.errors()
        ]
    return JSONResponse({"detail": detail}, status_code=422, headers={"Cache-Control": "no-store"})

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
