# -*- coding: utf-8 -*-
"""
聊天服务：软上下文、FC 一轮 search、调试头。

路由层只负责 HTTP；本模块可被 routers.chat 调用。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager

import anyio
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

from rag import config as rag_config
from schemas import ChatRequest
from tools import CHAT_TOOLS, TOOL_NAME_SEARCH, run_search_knowledge
from tools.rag_search import parse_tool_arguments

logger = logging.getLogger(__name__)

# 设环境变量 RT_CHAT_TIMING=1 时打印分段耗时（排查「回复慢」用，不是 pytest）
_CHAT_TIMING = os.environ.get("RT_CHAT_TIMING", "").strip() in ("1", "true", "yes")


def _tlog(label: str, t0: float) -> float:
    now = time.perf_counter()
    if _CHAT_TIMING:
        print(f"[chat_timing] {label}: {(now - t0) * 1000:.0f} ms", flush=True)
    return now


_RAG_QUERY_MAX_CHARS = 800
_RAG_HIT_MAX_CHARS = 300

# 告诉模型：工具可选，结合人格判断
TOOL_USAGE_HINT = (
    "\n\n【工具说明】你可以使用 search_knowledge 从本地知识库检索短文建议。"
    "是否调用由你根据人格与对话自行判断："
    "需要具体可执行做法时可以调用；"
    "若只需共情/陪伴/闲聊，或下方已有足够「本轮检索缓存」，可以不调用，直接以人格口吻回复。"
    "调用时用简短中文 query，不要整段粘贴超长剧本。"
)


def normalize_hit(h) -> dict:
    """统一成 {score, text, source}。"""
    if isinstance(h, dict):
        text = (h.get("text") or "").strip()
        score = h.get("score")
        source = h.get("source", "") or ""
    else:
        text = (h.text or "").strip()
        score = h.score
        source = h.source or ""
    if len(text) > _RAG_HIT_MAX_CHARS:
        text = text[:_RAG_HIT_MAX_CHARS] + "…"
    return {"score": score, "text": text, "source": source}


def build_soft_context_appendix(req: ChatRequest) -> str:
    """
    软上下文：不强制检索，只给模型线索。
    - rag_query：本轮用户新输入摘要
    - rag_hits：本轮其他人格已 search 过的缓存（可选用）
    """
    parts: list[str] = []
    q = (req.rag_query or "").strip()
    if q:
        if len(q) > _RAG_QUERY_MAX_CHARS:
            q = q[-_RAG_QUERY_MAX_CHARS:]
        parts.append(
            "\n\n【本轮用户新输入摘要（非检索结果，仅帮助你理解）】\n" + q
        )
    if req.rag_hits:
        lines = [
            "\n\n【本轮检索缓存（此前已查过的资料，可选参考；"
            "也可忽略或重新调用 search_knowledge）】"
        ]
        for i, h in enumerate(req.rag_hits, 1):
            nh = normalize_hit(h)
            lines.append(f"{i}. （相关度 {nh['score']}）{nh['text']}")
        parts.append("\n".join(lines))
    return "".join(parts)


def encode_rag_debug_header(info: dict) -> dict[str, str]:
    """调试信息放响应头（base64 JSON），供前端面板与 hits 缓存。"""
    raw = json.dumps(info, ensure_ascii=False).encode("utf-8")
    return {"X-Rag-Debug": base64.b64encode(raw).decode("ascii")}


class ChatError(Exception):
    def __init__(self, code: str, message: str, status: int, retryable: bool):
        self.status = status
        self.detail = {"code": code, "message": message, "retryable": retryable}
        super().__init__(code)


def _upstream_error(exc: Exception) -> ChatError:
    status = exc.status_code if isinstance(exc, APIStatusError) else None
    code = exc.code if isinstance(exc, APIStatusError) else None
    if status in (401, 403):
        return ChatError("API_KEY_REJECTED", "模型拒绝了当前 API key。", status, False)
    if status == 404 or code == "model_not_found":
        return ChatError("MODEL_NOT_FOUND", "模型不存在或当前账号无权使用。", 404, False)
    if status == 429:
        return ChatError("RATE_LIMITED", "模型请求过于频繁，请稍后重试。", 429, True)
    if status in (408, 504) or isinstance(exc, APITimeoutError):
        return ChatError("UPSTREAM_TIMEOUT", "模型响应超时，请重试。", 504, True)
    if status in (400, 422):
        return ChatError("INVALID_REQUEST", "模型服务拒绝了请求参数。", status, False)
    if (status is not None and status >= 500) or isinstance(exc, APIConnectionError):
        return ChatError("UPSTREAM_UNAVAILABLE", "模型服务暂不可用，请重试。", 503 if status == 503 else 502, True)
    return ChatError("GENERATION_FAILED", "模型生成失败，请重试。", 502, True)


def empty_response() -> ChatError:
    return ChatError("EMPTY_RESPONSE", "模型没有返回可展示的回复，请重试。", 502, True)


def _check_finish(choice) -> str | None:
    reason = choice.finish_reason
    if reason == "length":
        raise ChatError("OUTPUT_LIMIT_REACHED", "回复达到模型输出上限，请缩短上下文后重试。", 502, False)
    if reason not in (None, "stop", "tool_calls"):
        raise ChatError("GENERATION_FAILED", "模型未能完成回复。", 502, False)
    return reason


def _require_completion(reason: str | None) -> None:
    if reason is None:
        raise ChatError("GENERATION_FAILED", "模型连接提前结束，请重试。", 502, True)


@asynccontextmanager
async def _open_stream(client: AsyncOpenAI, model: str, messages: list[dict], **options):
    try:
        stream = await client.chat.completions.create(
            model=model, messages=messages, stream=True, temperature=0.7, **options,
        )
    except Exception as exc:
        raise _upstream_error(exc) from None

    try:
        yield stream
    finally:
        with anyio.CancelScope(shield=True):
            try:
                await stream.close()
            except Exception:
                logger.warning("Failed to close model stream")


async def _choices(stream) -> AsyncIterator:
    try:
        async for chunk in stream:
            if chunk.choices:
                yield chunk.choices[0]
    except Exception as exc:
        raise _upstream_error(exc) from None


def _empty_debug() -> dict:
    return {
        "skipped": True,
        "reason": "模型未调用 search_knowledge，直接以人格流式回复",
        "query": "",
        "mode": "no_tool",
        "top_k": rag_config.TOP_K,
        "threshold": rag_config.SIMILARITY_THRESHOLD,
        "hit_count": 0,
        "hits": [],
        "injected": False,
    }


def _accumulate_tool_delta(tool_acc: dict[int, dict], tool_calls_delta) -> None:
    for tc in tool_calls_delta:
        idx = tc.index if tc.index is not None else 0
        slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
        if tc.id:
            slot["id"] = tc.id
        if tc.function:
            slot["name"] += tc.function.name or ""
            slot["arguments"] += tc.function.arguments or ""


def _tool_calls_list(tool_acc: dict[int, dict]) -> list[dict]:
    return [
        {
            "id": slot["id"] or f"call_{idx}",
            "type": "function",
            "function": {
                "name": slot["name"] or TOOL_NAME_SEARCH,
                "arguments": slot["arguments"] or "{}",
            },
        }
        for idx, slot in sorted(tool_acc.items())
    ]


async def _stream_text(choices: AsyncIterator, first=None, leading: str = "") -> AsyncIterator[str]:
    choice = first if first is not None else await anext(choices, None)
    if choice is None:
        raise empty_response()
    if leading:
        yield leading
    while choice is not None:
        delta = choice.delta
        if delta and delta.content and not delta.tool_calls:
            yield delta.content
        reason = _check_finish(choice)
        if reason == "stop":
            return
        if reason == "tool_calls":
            raise ChatError("GENERATION_FAILED", "模型未能完成回复。", 502, True)
        choice = await anext(choices, None)
    _require_completion(None)


async def _append_tool_results(messages: list[dict], calls: list[dict], debug: dict) -> None:
    messages.append({"role": "assistant", "content": "", "tool_calls": calls})
    hits = []
    used_search = False
    reason = "模型没有提供可用的知识库查询，已继续生成回复"
    for call in calls:
        function = call["function"]
        content = "（本轮仅执行一次 search_knowledge，此调用已跳过。）"
        if not used_search and function["name"] == TOOL_NAME_SEARCH:
            args = parse_tool_arguments(function["arguments"])
            query = args.get("query")
            if isinstance(query, str) and query.strip():
                used_search = True
                try:
                    content, hits = await anyio.to_thread.run_sync(
                        run_search_knowledge, query.strip()[:_RAG_QUERY_MAX_CHARS],
                        abandon_on_cancel=True,
                    )
                    reason = f"知识库检索命中 {len(hits)} 条，已继续生成回复"
                except Exception:
                    content = "（知识库暂不可用，请直接按人格回复。）"
                    reason = "知识库暂不可用，已继续生成回复"
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
    debug.update(
        hits=hits, hit_count=len(hits), mode="tool_call",
        skipped=not hits, injected=bool(hits), reason=reason,
    )


@asynccontextmanager
async def run_chat_with_optional_tools(
    client: AsyncOpenAI, model: str, messages: list[dict],
) -> AsyncIterator[tuple[AsyncIterator[str], dict]]:
    """Open the visible reply after either the direct path or one tool round."""
    debug = _empty_debug()
    started = time.perf_counter()
    tool_acc: dict[int, dict] = {}
    async with _open_stream(client, model, messages, tools=CHAT_TOOLS, tool_choice="auto") as stream:
        async with aclosing(_choices(stream)) as choices:
            reason = None
            leading = []
            async for choice in choices:
                delta = choice.delta
                if delta and delta.tool_calls:
                    _accumulate_tool_delta(tool_acc, delta.tool_calls)
                elif delta and delta.content and not tool_acc:
                    if delta.content.strip():
                        _tlog("direct stream ready", started)
                        async with aclosing(_stream_text(choices, choice, "".join(leading))) as tokens:
                            yield tokens, debug
                        return
                    leading.append(delta.content)
                reason = _check_finish(choice)
                if reason is not None:
                    break

            if not tool_acc:
                raise empty_response()
            _require_completion(reason)

    messages = list(messages)
    await _append_tool_results(messages, _tool_calls_list(tool_acc), debug)
    async with _open_stream(client, model, messages) as stream:
        async with aclosing(_choices(stream)) as choices:
            async with aclosing(_stream_text(choices)) as tokens:
                _tlog("tool reply stream ready", started)
                yield tokens, debug
