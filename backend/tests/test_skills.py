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


def test_skills_for_goutou_includes_counsel():
    block = skills_for_persona("goutou")
    assert block
    assert "goutou_relationship_counsel" in block
    assert "情绪落地" in block or "事实" in block


def test_load_goutou_skill_file():
    text = load_skill_text("goutou_relationship_counsel")
    assert text
    assert "禁止" in text or "安全" in text


def test_skills_for_gentle_empty():
    # 默认未挂 skill
    assert skills_for_persona("gentle") == ""
    assert skills_for_persona("unknown_persona") == ""


def test_personas_include_goutou():
    from personas_data import PERSONAS

    assert "goutou" in PERSONAS
    assert PERSONAS["goutou"]["name"]
