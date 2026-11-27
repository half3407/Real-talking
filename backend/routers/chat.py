# -*- coding: utf-8 -*-
"""POST /api/chat — 拼 system、可选 FC、流式回传。"""

import json
import logging
from contextlib import AsyncExitStack, aclosing

import anyio
from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse

from chat_service import (
    TOOL_USAGE_HINT,
    ChatError,
    build_soft_context_appendix,
    encode_rag_debug_header,
    empty_response,
    run_chat_with_optional_tools,
)
from memory import build_memory_system_appendix
from model_client import ModelURLNotAllowed, new_async_model_client
from personas_data import BASE_RULES, PERSONAS, ROUNDTABLE_HINT
from schemas import ChatRequest
from skills import PERSONA_SKILLS, skills_for_persona

router = APIRouter(tags=["chat"])
logger = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}


def _build_messages(req: ChatRequest) -> tuple[list[dict], dict]:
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

    for item in memory_inject_meta["selected"]:
        item.pop("text", None)
    debug = {
        "persona_id": req.persona_id if req.persona_id in PERSONAS else "gentle",
        "skill_ids": [
            skill for skill in dict.fromkeys(req.skill_ids)
            if skill in PERSONA_SKILLS.get(req.persona_id, ())
        ],
        "skill_mounted": bool(skill_appendix),
        "memory_inject": memory_inject_meta,
    }
    return messages, debug


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _unexpected_error() -> ChatError:
    logger.error("Unexpected chat generation failure")
    return ChatError("GENERATION_FAILED", "模型生成失败，请重试。", 500, True)


async def _reply_body(first: str, tokens, sse: bool):
    yield _event("delta", {"text": first}) if sse else first
    try:
        async for token in tokens:
            yield _event("delta", {"text": token}) if sse else token
    except ChatError as exc:
        error = exc
    except Exception:
        error = _unexpected_error()
    else:
        if sse:
            yield _event("done", {"status": "complete"})
        return

    if sse:
        yield _event("error", error.detail)
        yield _event("done", {"status": "failed"})
    else:
        legacy_status = f"Error code: {error.status}. " if error.status in (401, 403) else ""
        yield f"\n\n[出错了:{legacy_status}{error.detail['message']}]"


async def _first_text(tokens) -> str:
    leading = []
    async for token in tokens:
        leading.append(token)
        if token.strip():
            return "".join(leading)
    raise empty_response()


async def _close_client(client) -> None:
    with anyio.CancelScope(shield=True):
        try:
            await client.close()
        except Exception:
            logger.warning("Failed to close model client")


class ChatResponse(Response):
    """Own upstream resources from preparation until completion or disconnect."""

    def __init__(self, request: ChatRequest):
        super().__init__()
        self.request = request

    async def __call__(self, scope, receive, send):
        async with anyio.create_task_group() as tasks:
            async def watch_disconnect():
                while True:
                    if (await receive())["type"] == "http.disconnect":
                        tasks.cancel_scope.cancel()
                        return

            tasks.start_soon(watch_disconnect)
            try:
                await self._send(scope, receive, send)
            except OSError:
                # ASGI servers may signal a disconnect through send().
                pass
            finally:
                tasks.cancel_scope.cancel()

    async def _send(self, scope, receive, send) -> None:
        req = self.request
        async with AsyncExitStack() as resources:
            try:
                if not req.api_key.strip() or not req.model.strip() or not req.messages:
                    raise ChatError("INVALID_REQUEST", "请提供 API key、模型和对话消息。", 400, False)
                client = new_async_model_client(req.api_key, req.base_url)
                resources.push_async_callback(_close_client, client)
                messages, metadata = await anyio.to_thread.run_sync(
                    _build_messages, req, abandon_on_cancel=True
                )
                tokens, debug = await resources.enter_async_context(
                    run_chat_with_optional_tools(client, req.model, messages)
                )
                first = await _first_text(tokens)
                headers = encode_rag_debug_header({**debug, **metadata})
            except ModelURLNotAllowed:
                error = ChatError("INVALID_REQUEST", "此模型服务地址未开放。", 400, False)
            except ChatError as exc:
                error = exc
            except Exception:
                error = _unexpected_error()
            else:
                sse = req.stream_protocol == "sse-v1"
                async with aclosing(_reply_body(first, tokens, sse)) as body:
                    response = StreamingResponse(
                        body, media_type="text/event-stream" if sse else "text/plain",
                        headers={**headers, **_NO_STORE, **({"X-Accel-Buffering": "no"} if sse else {})},
                    )
                    await response.stream_response(send)
                return
        response = JSONResponse({"detail": error.detail}, error.status, headers=_NO_STORE)
        await response(scope, receive, send)


@router.post("/api/chat", response_class=StreamingResponse)
async def chat(req: ChatRequest):
    return ChatResponse(req)
