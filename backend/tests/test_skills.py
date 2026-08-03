# -*- coding: utf-8 -*-
"""Skill 加载与按人格挂载。"""

from skills import load_skill_text, skills_for_persona
from skills import PERSONA_SKILLS  # noqa: F401 — 存在性


def test_load_existing_skill():
    text = load_skill_text("vito_clinical_three_steps")
    assert text
    # 文件应有实质内容
    assert len(text) > 20


def test_load_missing_skill_returns_empty():
    assert load_skill_text("definitely_not_a_skill_xyz") == ""


def test_skills_for_rational_includes_vito():
    block = skills_for_persona("rational")
    assert block
    assert "vito_clinical_three_steps" in block
    assert "本轮 Skill" in block


def test_skills_for_gentle_empty():
    # 默认未挂 skill
    assert skills_for_persona("gentle") == ""
    assert skills_for_persona("unknown_persona") == ""
