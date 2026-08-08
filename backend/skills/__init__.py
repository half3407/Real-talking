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


def skills_for_persona(
    persona_id: str,
    skill_ids: list[str] | None = None,
) -> str:
    """
    按人格汇总本轮 skill 文本，供拼进 system。

    - skill_ids is None：兼容旧调用，挂上该人格 PERSONA_SKILLS 全部
    - skill_ids == []：明确不挂（点卡「随便聊」）
    - skill_ids 非空：只挂白名单内且属于该人格的 id（防越权挂别人的 skill）
    """
    allowed = list(PERSONA_SKILLS.get(persona_id) or [])
    if not allowed and skill_ids is None:
        return ""

    if skill_ids is None:
        selected = allowed
    else:
        allowed_set = set(allowed)
        # 保序、去重、过滤非法 id
        seen: set[str] = set()
        selected = []
        for sid in skill_ids:
            if not sid or sid in seen or sid not in allowed_set:
                continue
            seen.add(sid)
            selected.append(sid)

    if not selected:
        return ""

    blocks: list[str] = []
    for sid in selected:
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
