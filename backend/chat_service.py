# -*- coding: utf-8 -*-
"""
聊天服务：软上下文、FC 一轮 search、调试头。

路由层只负责 HTTP；本模块可被 routers.chat 调用。
"""

from __future__ import annotations

import base64
import json
import os
import time
from typing import Any, Iterator

from openai import OpenAI

from rag import config as rag_config
from schemas import ChatRequest
from tools import CHAT_TOOLS, TOOL_NAME_SEARCH, run_search_knowledge
from tools.rag_search import parse_tool_arguments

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


def assistant_message_dict(message) -> dict:
    """把 SDK 的 assistant 消息（可能含 tool_calls）转成可再次提交的 dict。"""
    d: dict = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        d["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments or "{}",
                },
            }
            for tc in message.tool_calls
        ]
    return d


def _empty_debug() -> dict:
    return {
        "skipped": True,
        "reason": "",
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
        idx = tc.index if getattr(tc, "index", None) is not None else 0
        slot = tool_acc.setdefault(
            idx, {"id": "", "name": "", "arguments": ""}
        )
        if tc.id:
            slot["id"] = tc.id
        fn = getattr(tc, "function", None)
        if fn is not None:
            if fn.name:
                slot["name"] = (slot["name"] or "") + fn.name
            if fn.arguments:
                slot["arguments"] = (slot["arguments"] or "") + fn.arguments


def _tool_calls_list(tool_acc: dict[int, dict]) -> list[dict]:
    out = []
    for idx in sorted(tool_acc.keys()):
        slot = tool_acc[idx]
        out.append(
            {
                "id": slot["id"] or f"call_{idx}",
                "type": "function",
                "function": {
                    "name": slot["name"] or TOOL_NAME_SEARCH,
                    "arguments": slot["arguments"] or "{}",
                },
            }
        )
    return out


def _iter_stream_text(stream) -> Iterator[str]:
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta and delta.content:
            yield delta.content


def run_chat_with_optional_tools(
    client: OpenAI,
    model: str,
    messages: list[dict],
) -> tuple[Iterator[str], dict]:
    """
    Function calling 一轮（最多 search）+ **正文真流式**。

    返回 (token_iterator, rag_debug)：
      - 无 tool：首轮 stream=True，边生成边 yield（恢复流式体感）
      - 有 tool：收完首轮 tool_calls（不向用户吐字）→ 本地 search
        → 第二轮 stream=True 再 yield

    注意：HTTP 响应头在开流前固定，tool 路径的 hits 会在**开第二轮之前**写进 debug，
    因此 headers 仍能带上 X-Rag-Debug.hits。
    """
    debug = _empty_debug()
    t0 = time.perf_counter()
    msgs = list(messages)

    try:
        first_stream = client.chat.completions.create(
            model=model,
            messages=msgs,
            tools=CHAT_TOOLS,
            tool_choice="auto",
            temperature=0.7,
            stream=True,
        )
    except Exception as e:
        err_msg = str(e)
        debug["mode"] = "tool_error"
        debug["reason"] = f"首次补全失败: {err_msg}"

        def _err() -> Iterator[str]:
            yield f"\n\n[出错了:{err_msg}]"

        return _err(), debug

    tool_acc: dict[int, dict] = {}
    first_content: list[str] = []
    stream_iter = iter(first_stream)
    mode: str | None = None  # "content" | "tools"

    # 先读到能判定模式的 delta
    try:
        for chunk in stream_iter:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if not delta:
                continue
            if delta.tool_calls:
                mode = "tools"
                _accumulate_tool_delta(tool_acc, delta.tool_calls)
                continue
            if delta.content:
                if tool_acc:
                    # 极少：已有 tool 仍带 content → 忽略正文
                    continue
                mode = "content"
                first_content.append(delta.content)
                break
    except Exception as e:
        err_msg = str(e)
        debug["mode"] = "tool_error"
        debug["reason"] = f"首轮流式读取失败: {err_msg}"

        def _err2() -> Iterator[str]:
            yield f"\n\n[出错了:{err_msg}]"

        return _err2(), debug

    # —— 纯正文：把已缓冲的字 + 后续 chunk 流式吐出 ——
    if mode == "content" or (mode is None and not tool_acc and first_content):

        def gen_content() -> Iterator[str]:
            for p in first_content:
                yield p
            try:
                for chunk in stream_iter:
                    if not chunk.choices:
                        continue
                    d = chunk.choices[0].delta
                    if d and d.tool_calls:
                        # 异常路径：正文中途又 tool → 忽略 tool，继续若有 content
                        continue
                    if d and d.content:
                        yield d.content
            except Exception as e:
                yield f"\n\n[出错了:{e}]"

        debug["skipped"] = True
        debug["mode"] = "no_tool"
        debug["reason"] = "模型未调用 search_knowledge，直接以人格流式回复"
        _tlog("path=no_tool true streaming", t0)
        return gen_content(), debug

    # —— tool 路径：先抽干首轮剩余 delta（补全 arguments）——
    if mode == "tools" or tool_acc:
        try:
            for chunk in stream_iter:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.tool_calls:
                    _accumulate_tool_delta(tool_acc, delta.tool_calls)
        except Exception as e:
            err_msg = str(e)
            debug["mode"] = "tool_error"
            debug["reason"] = f"收 tool_calls 失败: {err_msg}"

            def _err3() -> Iterator[str]:
                yield f"\n\n[出错了:{err_msg}]"

            return _err3(), debug

        t1 = _tlog("1st_stream tools-only complete", t0)
        tool_list = _tool_calls_list(tool_acc)
        msgs.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": tool_list,
            }
        )

        collected_hits: list[dict] = []
        used_query = ""
        t_search0 = time.perf_counter()
        for tc in tool_list:
            name = tc["function"]["name"]
            args = parse_tool_arguments(tc["function"]["arguments"])
            if name == TOOL_NAME_SEARCH:
                used_query = (args.get("query") or "").strip()
                content, hits = run_search_knowledge(used_query)
                collected_hits.extend(hits)
                msgs.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": content,
                    }
                )
            else:
                msgs.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": f"（未知工具 {name}，已忽略）",
                    }
                )
        t2 = _tlog("tool_search_local", t_search0)

        debug["query"] = used_query
        debug["hits"] = collected_hits
        debug["hit_count"] = len(collected_hits)
        debug["mode"] = "tool_call"
        debug["skipped"] = len(collected_hits) == 0
        debug["injected"] = len(collected_hits) > 0
        debug["reason"] = (
            f"模型调用了 search_knowledge(query={used_query!r})，"
            f"命中 {len(collected_hits)} 条；二次流式生成回复"
        )
        debug["timing_ms"] = {
            "first_tools_ms": round((t1 - t0) * 1000),
            "search_ms": round((t2 - t_search0) * 1000),
        }

        try:
            second = client.chat.completions.create(
                model=model,
                messages=msgs,
                temperature=0.7,
                stream=True,
                tool_choice="none",
            )
        except TypeError:
            second = client.chat.completions.create(
                model=model,
                messages=msgs,
                temperature=0.7,
                stream=True,
            )
        except Exception as e:
            err_msg = str(e)
            debug["mode"] = "tool_error"
            debug["reason"] = f"二次流式失败: {err_msg}"

            def _err4() -> Iterator[str]:
                yield f"\n\n[出错了:{err_msg}]"

            return _err4(), debug

        _tlog("2nd_stream opened", t0)

        def gen_after_tools() -> Iterator[str]:
            try:
                yield from _iter_stream_text(second)
            except Exception as e:
                yield f"\n\n[出错了:{e}]"

        return gen_after_tools(), debug

    # 空输出
    debug["mode"] = "no_tool"
    debug["reason"] = "模型无正文也无 tool_calls"
    debug["skipped"] = True

    def _empty() -> Iterator[str]:
        if False:
            yield ""

    return _empty(), debug
