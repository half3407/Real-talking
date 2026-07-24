# -*- coding: utf-8 -*-
"""
Tool：search_knowledge

从本地 Chroma 知识库语义检索。供模型 function calling 可选调用，
也可被后端直接调用（与旧版「强制 search」相同底层）。
"""

from __future__ import annotations

import json

from rag import init_rag, search as rag_search

# 与 OpenAI / DeepSeek tools 字段对齐的名字
TOOL_NAME_SEARCH = "search_knowledge"

# 给模型看的工具说明书 + JSON Schema（不是 Python 源码）
SEARCH_TOOL_OPENAI_SCHEMA = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_SEARCH,
        "description": (
            "从本地知识库检索与用户困扰相关的短文建议（如睡眠、压力、情绪调节、边界等）。"
            "当你需要可执行的具体做法、步骤或补充依据时调用；"
            "若本轮只需共情陪伴、闲聊，或 system 里已有足够【本轮检索缓存】，可以不调用。"
            "query 请用简短中文概括用户核心困扰，不要整段复制超长剧本。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "检索用的简短中文查询词或一句话",
                }
            },
            "required": ["query"],
        },
    },
}


def run_search_knowledge(query: str) -> tuple[str, list[dict]]:
    """
    执行检索。
    返回：
      content: 给模型看的 tool 消息正文（字符串）
      hits:    [{score, text, source}, ...] 供调试头与前端缓存
    """
    q = (query or "").strip()
    if not q:
        return "（search_knowledge：query 为空，未检索）", []

    try:
        init_rag()
        hits = rag_search(q)
    except Exception as e:
        return f"（search_knowledge 失败：{e}）", []

    if not hits:
        return (
            f"（search_knowledge：query={q!r}，无过阈值的结果。"
            "可直接按人格回复，勿编造知识库条目。）"
        ), []

    # 截断单条，控制二次请求的 token
    lines = [f"检索 query：{q}", f"共 {len(hits)} 条："]
    norm_hits: list[dict] = []
    for i, h in enumerate(hits, 1):
        text = (h.get("text") or "").strip()
        if len(text) > 300:
            text = text[:300] + "…"
        score = h.get("score")
        source = h.get("source", "") or ""
        lines.append(f"{i}. (相关度 {score}) {text}")
        norm_hits.append({"score": score, "text": text, "source": source})

    return "\n".join(lines), norm_hits


def parse_tool_arguments(arguments: str | dict) -> dict:
    """模型有时返回 JSON 字符串，统一成 dict。"""
    if isinstance(arguments, dict):
        return arguments
    try:
        return json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return {"query": str(arguments or "")}
