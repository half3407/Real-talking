# -*- coding: utf-8 -*-
"""
测量点卡聊天路径的延迟结构（不是 pytest 功能测试）。

用法（在 backend 目录）:
  # 1) 只分析代码路径 + 本地耗时（不调大模型）
  python scripts/bench_chat_latency.py

  # 2) 真调 DeepSeek（需环境变量）
  set DEEPSEEK_API_KEY=sk-...
  python scripts/bench_chat_latency.py --live

  # 可选
  python scripts/bench_chat_latency.py --live --model deepseek-v4-flash --persona gentle

解读：
  - TTFB：发出请求到收到第一个字
  - total：到收完
  - 若 no_tool 且 TTFB ≈ total：说明首包前整段已生成完（当前架构常见）
"""

from __future__ import annotations

import argparse
import os
import sys
import time

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)


def bench_local() -> None:
    """不调模型：测拼装、Skill、Memory 选取等本地成本。"""
    from personas_data import PERSONAS, BASE_RULES, ROUNDTABLE_HINT
    from skills import skills_for_persona
    from memory.format import build_memory_system_appendix
    from chat_service import build_soft_context_appendix
    from schemas import ChatRequest, Message

    print("=== 本地路径计时（无 API）===\n")

    t0 = time.perf_counter()
    for _ in range(100):
        _ = skills_for_persona("rational")
        _ = skills_for_persona("goutou")
    t_skill = (time.perf_counter() - t0) * 10  # ms per call 平均×100 → 换算单次 ms
    print(f"Skill 加载×100: {t_skill:.2f} ms/次 量级")

    facts = [{"id": str(i), "text": f"用户事实编号{i}条内容"} for i in range(8)]
    t0 = time.perf_counter()
    for _ in range(50):
        build_memory_system_appendix(True, facts, query="睡不着")
    print(f"Memory 注入选取×50（≤12 全量）: {(time.perf_counter()-t0)/50*1000:.2f} ms/次")

    facts_many = [{"id": str(i), "text": f"用户事实编号{i}足够长一点"} for i in range(20)]
    t0 = time.perf_counter()
    for _ in range(5):
        build_memory_system_appendix(True, facts_many, query="他不回消息")
    print(
        f"Memory 注入选取×5（>12，可能走向量/回退）: "
        f"{(time.perf_counter()-t0)/5*1000:.2f} ms/次"
    )

    req = ChatRequest(
        messages=[Message(role="user", content="测试")],
        api_key="x",
        rag_query="最近睡不着",
    )
    t0 = time.perf_counter()
    for _ in range(100):
        build_soft_context_appendix(req)
    print(f"软上下文拼接×100: {(time.perf_counter()-t0)/100*1000:.2f} ms/次")

    # 拼一整段 system 长度（影响模型侧，不花本地时间）
    p = PERSONAS["rational"]
    sys_len = len(
        p["prompt"]
        + BASE_RULES
        + ROUNDTABLE_HINT
        + skills_for_persona("rational")
        + build_memory_system_appendix(True, facts, "")[0]
    )
    print(f"\n示例 system 长度（rational+skill+8记忆）≈ {sys_len} 字")
    print("（system 越长，模型预填越慢——这是云端账单，不是本机 M4）")

    print(
        """
=== 架构结论（代码已写死，无需测也能确认）===

chat 路径 run_chat_with_optional_tools（2026-08 起）：
  ① stream=True 首轮；一旦出现 content delta → 真流式 yield（no_tool）
  ② 若出现 tool_calls → 收完 arguments → 本地 search → 第二轮 stream yield
  ③ 调了 search → 两次 LLM + 检索（首包会更晚）

若仍慢：模型/网络/长 system+剧本；或 Memory>12 冷启动 encode（有缓存后应改善）。
"""
    )


def bench_live(model: str, persona_id: str, base_url: str) -> None:
    """真请求：测 TTFB 与总耗时。"""
    from openai import OpenAI
    from personas_data import PERSONAS, BASE_RULES, ROUNDTABLE_HINT
    from skills import skills_for_persona
    from chat_service import TOOL_USAGE_HINT, run_chat_with_optional_tools

    key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        print("未设置 DEEPSEEK_API_KEY / OPENAI_API_KEY，跳过 --live")
        return

    client = OpenAI(api_key=key, base_url=base_url)
    persona = PERSONAS.get(persona_id, PERSONAS["gentle"])
    system = (
        persona["prompt"]
        + "\n\n"
        + BASE_RULES
        + "\n"
        + ROUNDTABLE_HINT
        + skills_for_persona(persona_id)
        + TOOL_USAGE_HINT
    )
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                "【圆桌记录】\n【用户】最近有点累，睡不好。\n\n"
                f"现在请【{persona['name']}】简短回复一两句即可。"
            ),
        },
    ]

    print(f"=== 线上计时 model={model} persona={persona_id} ===\n")
    t0 = time.perf_counter()
    token_iter, debug = run_chat_with_optional_tools(client, model, messages)
    t_open = time.perf_counter()
    print(f"run_chat 返回迭代器: {(t_open - t0)*1000:.0f} ms")
    print(f"rag mode={debug.get('mode')} reason={debug.get('reason')}")

    n = 0
    t_first = None
    chunks: list[str] = []
    for piece in token_iter:
        if not piece:
            continue
        if t_first is None:
            t_first = time.perf_counter()
        chunks.append(piece)
        n += 1
    t_end = time.perf_counter()
    text = "".join(chunks)
    print(f"正文 {len(text)} 字，yield 次数≈{n}")
    if t_first:
        print(f"TTFB（首字）: {(t_first - t0)*1000:.0f} ms")
    print(f"total: {(t_end - t0)*1000:.0f} ms")
    if n <= 1 and len(text) > 40:
        print("⚠ yield 次数很少：可能仍未真流式（或模型一次吐完）")
    print(f"预览: {text[:120]!r}…")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="调用真实 API")
    ap.add_argument("--model", default="deepseek-v4-flash")
    ap.add_argument("--persona", default="gentle")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    args = ap.parse_args()

    bench_local()
    if args.live:
        print()
        bench_live(args.model, args.persona, args.base_url)


if __name__ == "__main__":
    main()
