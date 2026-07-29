# -*- coding: utf-8 -*-
"""
Memory 展示与 system 注入格式化。

- build_prompt_to_user：申请单文案模板
- build_memory_system_appendix：读路径选取 + 拼 system 附录
  返回 (附录字符串, 注入元数据) —— 元数据进 X-Rag-Debug.memory_inject，供前端 M2 面板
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
) -> tuple[str, dict]:
    """
    生成 system 中的【关于用户的已知事实】段落。

    返回：
      appendix: 拼进 system 的文本；无注入时为 ""
      meta: {
        enabled, mode, pool_size, selected: [{id, text, pick, score}],
      }
      供响应头调试，让前端看见「本轮到底塞了哪些记忆、为何选中」。
    """
    empty_meta = {
        "enabled": bool(memory_enabled),
        "mode": "none",
        "pool_size": 0,
        "selected": [],
    }

    if not memory_enabled:
        return "", {**empty_meta, "mode": "disabled"}

    selected, debug = select_memory_facts_for_prompt(memory_facts, query=query)
    meta = {
        "enabled": True,
        "mode": debug.get("mode") or "empty",
        "pool_size": debug.get("pool_size", 0),
        "query_used": debug.get("query_used", False),
        "related": debug.get("related"),
        "diversity": debug.get("diversity"),
        "embed_error": debug.get("embed_error"),
        # 前端列表展示用
        "selected": [
            {
                "id": s.get("id"),
                "text": s.get("text") or "",
                "pick": s.get("pick") or "",
                "score": s.get("score"),
            }
            for s in selected
        ],
    }

    if not selected:
        return "", meta

    mode = meta["mode"]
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

    return "\n".join(lines), meta
