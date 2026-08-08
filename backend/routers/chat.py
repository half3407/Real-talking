# -*- coding: utf-8 -*-
"""POST /api/chat — 拼 system、可选 FC、流式回传。"""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from openai import OpenAI

from chat_service import (
    TOOL_USAGE_HINT,
    build_soft_context_appendix,
    encode_rag_debug_header,
    run_chat_with_optional_tools,
)
from memory import build_memory_system_appendix
from personas_data import BASE_RULES, PERSONAS, ROUNDTABLE_HINT
from schemas import ChatRequest
from skills import skills_for_persona

router = APIRouter(tags=["chat"])


@router.post("/api/chat")
def chat(req: ChatRequest):
    # 用用户这次带来的 key 创建客户端;用完即弃,绝不存库、绝不打印
    client = OpenAI(api_key=req.api_key, base_url=req.base_url)

    persona = PERSONAS.get(req.persona_id, PERSONAS["gentle"])
    others = [
        PERSONAS[i]
        for i in req.present_ids
        if i in PERSONAS and i != req.persona_id
    ]
    roster = ""
    if others:
        lines = "；".join(f"{p['name']}({p['desc']})" for p in others)
        roster = (
            f"\n本场在座的还有:{lines}。"
            "你可以认同、补充,也可以直接点名反驳、抬杠他们的观点——用你自己的风格表达立场即可。"
            "（注意:反驳是说出你自己的看法,不是替他们说话或复述他们的台词。）"
        )

    # 前端 skill_ids：[] 不挂；["vito_…"] 只挂该条（须属本人格）
    skill_appendix = skills_for_persona(req.persona_id, req.skill_ids)
    soft_ctx = build_soft_context_appendix(req)
    # Memory 附录 + 注入元数据（前端 M2：本轮塞了哪些条）
    memory_appendix, memory_inject_meta = build_memory_system_appendix(
        req.memory_enabled,
        req.memory_facts,
        query=req.rag_query or "",
    )
    # 用户称呼（显示名）：只进文字提示，不传头像
    name = (req.user_display_name or "").strip()
    if name:
        name_short = name[:24]
        user_name_appendix = (
            f"\n\n【用户称呼】请将用户视为「{name_short}」。"
            f"在合适时可用这个名字自然称呼对方；不要过度重复，也不要编造对方没说过的身份。"
        )
    else:
        user_name_appendix = ""

    system_prompt = (
        persona["prompt"]
        + "\n\n"
        + BASE_RULES
        + "\n"
        + ROUNDTABLE_HINT
        + roster
        + skill_appendix
        + TOOL_USAGE_HINT
        + soft_ctx
        + memory_appendix
        + user_name_appendix
    )

    messages = [{"role": "system", "content": system_prompt}]
    messages += [m.model_dump() for m in req.messages]

    # token 迭代器：无 tool 时首轮真流式；有 tool 时等 search 后再流式二轮
    token_iter, rag_debug = run_chat_with_optional_tools(
        client, req.model, messages
    )
    rag_debug["persona_id"] = req.persona_id
    rag_debug["skill_ids"] = list(req.skill_ids or [])
    rag_debug["skill_mounted"] = bool(skill_appendix)
    # 与 RAG tool 调试同头，避免再开 CORS 字段；前端读 memory_inject
    rag_debug["memory_inject"] = memory_inject_meta

    def generate():
        try:
            for piece in token_iter:
                if piece:
                    yield piece
        except Exception as e:
            # 先固化字符串：避免 except 结束后 e 被清掉导致闭包二次报错
            yield f"\n\n[出错了:{e}]"

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
        headers=encode_rag_debug_header(rag_debug),
    )
