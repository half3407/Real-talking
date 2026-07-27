# -*- coding: utf-8 -*-
"""
聊天服务：软上下文、FC 一轮 search、调试头。

路由层只负责 HTTP；本模块可被 routers.chat 调用。
"""

from __future__ import annotations

import base64
import json

from openai import OpenAI

from rag import config as rag_config
from schemas import ChatRequest
from tools import CHAT_TOOLS, TOOL_NAME_SEARCH, run_search_knowledge
from tools.rag_search import parse_tool_arguments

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


def run_chat_with_optional_tools(
    client: OpenAI,
    model: str,
    messages: list[dict],
) -> tuple:
    """
    Function calling 一轮（最多调一次 search）。
    返回 (final_stream_or_none, plain_text_or_none, rag_debug)
    """
    debug = {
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

    try:
        first = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=CHAT_TOOLS,
            tool_choice="auto",
            temperature=0.7,
            stream=False,
        )
    except Exception as e:
        debug["mode"] = "tool_error"
        debug["reason"] = f"首次补全失败: {e}"
        return None, f"\n\n[出错了:{e}]", debug

    choice = first.choices[0].message
    tool_calls = choice.tool_calls or []

    if not tool_calls:
        text = choice.content or ""
        debug["skipped"] = True
        debug["reason"] = "模型未调用 search_knowledge，直接以人格回复"
        debug["mode"] = "no_tool"
        return None, text, debug

    messages.append(assistant_message_dict(choice))
    collected_hits: list[dict] = []
    used_query = ""

    for tc in tool_calls:
        name = tc.function.name
        args = parse_tool_arguments(tc.function.arguments)
        if name == TOOL_NAME_SEARCH:
            used_query = (args.get("query") or "").strip()
            content, hits = run_search_knowledge(used_query)
            collected_hits.extend(hits)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": content,
                }
            )
        else:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": f"（未知工具 {name}，已忽略）",
                }
            )

    debug["query"] = used_query
    debug["hits"] = collected_hits
    debug["hit_count"] = len(collected_hits)
    debug["mode"] = "tool_call"
    debug["skipped"] = len(collected_hits) == 0
    debug["injected"] = len(collected_hits) > 0
    debug["reason"] = (
        f"模型调用了 search_knowledge(query={used_query!r})，"
        f"命中 {len(collected_hits)} 条；将二次请求生成最终回复"
    )

    try:
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7,
            stream=True,
            tool_choice="none",
        )
        return stream, None, debug
    except TypeError:
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7,
            stream=True,
        )
        return stream, None, debug
    except Exception as e:
        debug["mode"] = "tool_error"
        debug["reason"] = f"二次流式失败: {e}"
        return None, f"\n\n[出错了:{e}]", debug
