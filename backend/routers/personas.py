# -*- coding: utf-8 -*-
"""GET /api/personas — 人格卡片列表（不含长 prompt）。"""

from fastapi import APIRouter

from personas_data import PERSONAS

router = APIRouter(tags=["personas"])


@router.get("/api/personas")
def list_personas():
    return [
        {"id": pid, "name": p["name"], "emoji": p["emoji"], "desc": p["desc"]}
        for pid, p in PERSONAS.items()
    ]
