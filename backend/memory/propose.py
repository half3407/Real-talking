# -*- coding: utf-8 -*-
"""
Memory propose：M1+M2 用独立 LLM 请求抽取候选事实（不扮演圆桌人格）。

流程：
  user_text → chat.completions（JSON 数组）→ 解析校验 → 调用方再跑 M4

注意：
  - 服务端不落盘；结果由前端写入 pending
  - 默认不把全量 Memory 塞进模型（去重靠 M4）
"""

from __future__ import annotations

import json
import re
from typing import Any

from openai import OpenAI

# 与 format / 前端截断一致
_FACT_MAX = 120
_QUOTE_MAX = 200
_USER_TEXT_MAX = 2000
# 模型自报 confidence 下限（感情类可略低，仍须 ≥ 此值）
_CONF_MIN = 0.4

_EXTRACT_SYSTEM = """你是「用户事实抽取器」，不是聊天助手，不要共情、不要给建议、不要安慰。

## 材料范围（收紧）
- 输入【用户原文】里只有用户自己说的话。
- 只根据这段原文抽取；禁止编造；禁止把「可能/大概」脑补成确定事实。
- 禁止使用：AI 的回复、圆桌剧本说明、旁白、你对用户的心理分析。

## 应该记什么（跨会话仍有用）
优先记用户用第一人称表达的、会持续影响后续对话的信息，例如：
- 身份/处境：工作节奏、学业、居住、作息（如「近期上夜班」）
- 健康/边界：过敏、明确不想被怎样建议
- 进行中的主题：备考、求职、分手恢复期、搬家等
- 偏好：明确的兴趣、习惯（如「在学吉他」）
- 感情/关系（允许，且很重要）：暗恋、喜欢某人但不可得、正在追求/结束一段关系、与家人关系紧张等
  · 写成中性短句，例如：「对一位不可得的女生有好感」「正处于单恋困扰」
  · 即使用了「似乎」「可能」「有点」，也可记，但 fact_text 用「自述…」或中性表述，confidence 可 0.45～0.75

## 不要记什么（收紧）
- 纯当下情绪宣泄且无对象/主题（如只说「好烦啊」「累」且无其它信息）
- 玩笑、反讽、角色扮演口吻下的夸张设定
- 他人的可识别隐私：真实姓名、学校全称、公司名、住址、联系方式、外貌细节到能认出人的程度
  · 可用「某位女生/同事/前任」等笼统指称，不要写对方名字
- 把你（抽取器）的推断写成用户没说过的事实（如擅自写「童年创伤」）
- 一次性吐槽且无持续含义的话

## 输出格式
1. fact_text：第三人称或中性短句，≤40 个汉字。例：「近期上夜班」「对一位不可得的女生有好感」
2. source_quote：必须是用户原文中的连续摘录（可短）
3. category：work | health | preference | relationship | other
4. confidence：0～1；吃不准可偏低，但不要因「是感情」就整段不输出
5. 若确实没有可记内容，返回 []
6. 只输出一个 JSON 数组，不要 markdown，不要其它说明

数组元素：
{"fact_text":"短事实","source_quote":"原文摘录","category":"work|health|preference|relationship|other","confidence":0.0到1.0}
"""


def _strip_code_fence(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _parse_json_array(text: str) -> list:
    raw = _strip_code_fence(text)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # 容错：截取第一个 [ ... ] 再试
        m = re.search(r"\[[\s\S]*\]", raw)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
    return data if isinstance(data, list) else []


def _normalize_candidate(obj: Any) -> dict | None:
    if not isinstance(obj, dict):
        return None
    fact = obj.get("fact_text") or obj.get("text")
    if not isinstance(fact, str) or not fact.strip():
        return None
    fact = fact.strip()
    if len(fact) > _FACT_MAX:
        fact = fact[:_FACT_MAX] + "…"
    quote = obj.get("source_quote") or obj.get("quote")
    quote = quote.strip() if isinstance(quote, str) else ""
    if len(quote) > _QUOTE_MAX:
        quote = quote[:_QUOTE_MAX] + "…"
    category = obj.get("category")
    cat = (category.strip() if isinstance(category, str) else "") or "other"
    try:
        conf = float(obj.get("confidence", 0.7))
    except (TypeError, ValueError):
        conf = 0.7
    conf = max(0.0, min(1.0, conf))
    if conf < _CONF_MIN:
        return None
    return {
        "fact_text": fact,
        "source_quote": quote,
        "category": cat,
        "confidence": conf,
    }


def extract_memory_candidates(
    client: OpenAI,
    model: str,
    user_text: str,
) -> tuple[list[dict], str]:
    """
    调用模型抽取候选。
    返回 (candidates, extract_note)
    """
    text = (user_text or "").strip()
    if not text:
        return [], "user_text 为空"
    if len(text) > _USER_TEXT_MAX:
        text = text[-_USER_TEXT_MAX:]

    # 请求异常交给 HTTP 层返回失败，同一段用户原文仍可重试。
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _EXTRACT_SYSTEM},
            {
                "role": "user",
                "content": f"【用户原文】\n{text}\n\n请输出 JSON 数组：",
            },
        ],
        temperature=0.2,
    )
    content = (resp.choices[0].message.content or "").strip()

    parsed = _parse_json_array(content)
    out: list[dict] = []
    for item in parsed:
        norm = _normalize_candidate(item)
        if norm:
            out.append(norm)

    note = f"模型返回 {len(parsed)} 项，校验后 {len(out)} 项"
    return out, note
