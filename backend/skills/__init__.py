# -*- coding: utf-8 -*-
"""
纯 prompt Skill 加载器。

Skill = 可插拔的专项任务说明（流程 + 输出格式），本阶段不调用 Tool。
按人格 id 决定本轮要挂上哪些 skill 文本，再拼进 system。
"""

from __future__ import annotations

import os

# backend/skills/
_SKILLS_DIR = os.path.dirname(os.path.abspath(__file__))

# 人格 id → 本轮默认挂载的 skill 文件名（不含路径，.md）
# 以后加 skill：改此表 + 新增 md 文件即可
PERSONA_SKILLS: dict[str, list[str]] = {
    "rational": ["vito_clinical_three_steps"],
    "goutou": ["goutou_relationship_counsel"],
    # "gentle": [],
    # "qiang": ["qiang_action_close"],
}


def load_skill_text(skill_id: str) -> str:
    """
    读取单个 skill 的 markdown 正文。
    文件不存在时返回空串，不抛错（聊天降级为无人 skill）。
    """
    path = os.path.join(_SKILLS_DIR, f"{skill_id}.md")
    if not os.path.isfile(path):
        print(f"[Skill] 未找到文件: {path}")
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError as e:
        print(f"[Skill] 读取失败 {skill_id}: {e}")
        return ""


def skills_for_persona(persona_id: str) -> str:
    """
    按人格汇总本轮 skill 文本，供拼进 system。
    无人设绑定 skill 时返回 ""。
    """
    ids = PERSONA_SKILLS.get(persona_id) or []
    if not ids:
        return ""

    blocks: list[str] = []
    for sid in ids:
        body = load_skill_text(sid)
        if not body:
            continue
        # 包一层标记，便于和人设、RAG 附录区分
        blocks.append(
            f"\n\n【本轮 Skill：{sid}】\n"
            "（以下为专项任务流程，优先级高于笼统闲聊；仍须遵守全局安全规则与圆桌规则。）\n\n"
            f"{body}"
        )
    return "".join(blocks)
