# -*- coding: utf-8 -*-
"""
显式 Tool 注册表。

Tool = 可执行函数（有参数、有返回值）。是否调用可由：
  - 后端规则写死，或
  - 模型 function calling 自行选择（本项目 chat 路径尝试后者）。
"""

from tools.rag_search import (
    SEARCH_TOOL_OPENAI_SCHEMA,
    TOOL_NAME_SEARCH,
    run_search_knowledge,
)

# 发给聊天模型的 tools 列表（OpenAI / DeepSeek 兼容格式）
CHAT_TOOLS = [SEARCH_TOOL_OPENAI_SCHEMA]

__all__ = [
    "CHAT_TOOLS",
    "TOOL_NAME_SEARCH",
    "run_search_knowledge",
    "SEARCH_TOOL_OPENAI_SCHEMA",
]
