# -*- coding: utf-8 -*-
"""
Memory 展示与 system 注入格式化。

- build_prompt_to_user：申请单文案模板（M3）
- build_memory_system_appendix：读路径；内部会做向量混合选取（见 retrieve.py）
"""

from __future__ import annotations

from memory.retrieve import select_memory_facts_for_prompt


def build_prompt_to_user(source_quote: str, fact_text: str) -> str:
    """
    申请单展示话术（模板，不调 LLM）。
    例：关于您提到的「…」，我们整理为：…。要记入吗？
    """
    f = (fact_text or "").strip()
    q = (source_quote or "").strip()
    if q:
        short = q if len(q) <= 48 else q[:48] + "…"
        return f"关于您提到的「{short}」，我们整理为：{f}。要记入「我的记忆」吗？"
    return f"整理为：{f}。要记入「我的记忆」吗？"


def build_memory_system_appendix(
    memory_enabled: bool,
    memory_facts: list | None,
    query: str = "",
) -> str:
    """
    生成 system 中的【关于用户的已知事实】段落。

    query：本段用户话（如 rag_query），供条数多时向量选相关条；
           空则头部 + 多样性抽样。

    memory_facts：前端 active 列表（可多于最终注入数，后端会筛）。
    """
    if not memory_enabled:
        return ""

    selected, debug = select_memory_facts_for_prompt(memory_facts, query=query)
    if not selected:
        return ""

    mode = debug.get("mode", "")
    lines: list[str] = [
        "\n\n【关于用户的已知事实】",
        "（用户已确认的跨会话记忆；不是知识库检索，也不是本场全部档案。）",
        "使用方式：",
        "- 用你的人格语气自然参考；勿宣读「档案/第几条」；勿编造列表外的用户事实。",
        "- 不必每条都用。可在共情后轻轻关联其中一条具体事实（例如用户说空虚、没事做时，"
        "可问起列表里某个进行中的小兴趣/计划），但不要生硬、不要一次提很多条。",
        "- 若与本场用户原话冲突，以本场原话为准。",
    ]
    if mode == "full":
        lines.append("（本轮：记忆条数较少，已附全部已确认事实。）")
    elif mode == "vector_hybrid":
        lines.append(
            "（本轮：部分与当前话相关，部分为多样化抽样，便于你做不生硬的关联提起。）"
        )
    elif mode in ("head_diversity", "head_fallback"):
        lines.append("（本轮：附较新条目 + 少量抽样，非全库。）")

    for i, item in enumerate(selected, 1):
        tag = ""
        if item.get("pick") == "diversity":
            tag = " · 抽样"
        elif item.get("pick") == "related" and item.get("score") is not None:
            tag = f" · 相关 {item['score']}"
        lines.append(f"{i}. {item['text']}{tag}")

    return "\n".join(lines)
