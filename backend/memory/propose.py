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
_CONF_MIN = 0.45  # 低于此不进候选（模型自报 confidence）

_EXTRACT_SYSTEM = """你是「用户事实抽取器」，不是聊天助手，不要共情、不要给建议。

任务：从【用户原文】中找出适合跨会话长期记住的稳定事实（身份处境、持续状态、明确偏好、健康边界、进行中的重要主题等）。

必须遵守：
1. 只根据用户原文，禁止编造、禁止把推断当事实。
2. 不要记：纯情绪宣泄、一次性吐槽、玩笑反讽、AI 没说过的内容、对他人的隐私细节。
3. 每条 fact_text 写成第三人称或中性短句（如「近期上夜班」「正在备考」），不超过 40 个汉字。
4. source_quote 必须是原文中的短摘录；没有把握就跳过该条。
5. 若没有值得记的内容，返回空数组 []。
6. 只输出一个 JSON 数组，不要 markdown，不要其它说明。

数组元素格式：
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
    fact = (obj.get("fact_text") or obj.get("text") or "").strip()
    if not fact:
        return None
    if len(fact) > _FACT_MAX:
        fact = fact[:_FACT_MAX] + "…"
    quote = (obj.get("source_quote") or obj.get("quote") or "").strip()
    if len(quote) > _QUOTE_MAX:
        quote = quote[:_QUOTE_MAX] + "…"
    cat = (obj.get("category") or "other").strip() or "other"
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
    返回 (candidates, raw_or_error_note)
    """
    text = (user_text or "").strip()
    if not text:
        return [], "user_text 为空"
    if len(text) > _USER_TEXT_MAX:
        text = text[-_USER_TEXT_MAX:]

    try:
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
            # 抽取任务不需要很长
        )
        content = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        return [], f"模型请求失败: {e}"

    parsed = _parse_json_array(content)
    out: list[dict] = []
    for item in parsed:
        norm = _normalize_candidate(item)
        if norm:
            out.append(norm)

    note = f"模型返回 {len(parsed)} 项，校验后 {len(out)} 项"
    return out, note
