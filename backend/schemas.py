# -*- coding: utf-8 -*-
"""API 请求/响应模型。"""

from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, Field, FiniteFloat, StringConstraints


WorkspaceID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Timestamp = Annotated[int, Field(ge=0, le=2**63 - 1)]


class ConversationBody(BaseModel):
    id: WorkspaceID
    title: str | None = ""
    messages: list[dict] = Field(default_factory=list)
    updatedAt: Timestamp | None = Field(
        default=None, validation_alias=AliasChoices("updatedAt", "updated_at")
    )
    createdAt: Timestamp | None = Field(
        default=None, validation_alias=AliasChoices("createdAt", "created_at")
    )


class MemoryItemBody(BaseModel):
    id: WorkspaceID
    status: Literal["active", "pending", "archived", "rejected"] | None = None
    fact_text: str | None = ""
    source_quote: str | None = ""
    prompt_to_user: str | None = ""
    category: str | None = ""
    confidence: FiniteFloat | None = None
    origin: str | None = "manual"
    action_hint: str | None = "new"
    related_id: str | None = None
    segment_hash: str | None = None
    created_at: Timestamp | None = None
    updated_at: Timestamp | None = None
    resolved_at: Timestamp | None = None


class MemoryPutBody(BaseModel):
    memory_enabled: bool | None = None
    items: list[MemoryItemBody] = Field(default_factory=list)


class ImportBody(BaseModel):
    conversations: list[ConversationBody] = Field(default_factory=list)
    memory_items: list[MemoryItemBody] = Field(default_factory=list)
    memory_enabled: bool | None = None
    mode: str = "merge"

class Message(BaseModel):
    role: str          # "user" 或 "assistant"
    content: str


class RagHit(BaseModel):
    """前端复用的单条命中（本轮首次检索后缓存，连点其他人格时带回）。"""
    score: float | None = None
    text: str = ""
    source: str = ""


class MemoryFact(BaseModel):
    """
    单条已确认的用户记忆（仅 active，由前端从 localStorage 挑选后上传）。
    后端不落盘；只用于本次 system 弱引用注入。
    """
    id: str = ""       # 可选，调试用
    text: str = ""     # 短事实正文


class ChatRequest(BaseModel):
    messages: list[Message]                        # 前端常为一条「圆桌剧本」user
    api_key: str
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-v4-flash"
    persona_id: str = "gentle"
    present_ids: list[str] = []
    # 本轮用户新话摘要（给模型参考；不再后端强制 search）
    rag_query: str = ""
    # 本轮此前 tool 检索到的 hits 缓存（软提示；模型仍可再 search）
    rag_hits: list[RagHit] = []
    # —— Memory（P1）：跨会话用户事实；与 RAG 知识库无关 ——
    # 总开关：False 时即使带了 memory_facts 也忽略（后端二次守门）
    memory_enabled: bool = False
    # 仅 status=active 的短句列表；pending 禁止传入
    memory_facts: list[MemoryFact] = []
    # 用户显示名：给 AI 称呼用（头像不进模型）
    user_display_name: str = ""
    # —— Skill（前端浮层选择）——
    # 空列表 = 本轮不挂 skill（点卡随便聊）；非空 = 只挂白名单内 id
    # 未传字段时默认 []（不再「点谁自动全挂」）
    skill_ids: list[str] = []
    stream_protocol: Literal["text-v1", "sse-v1"] = "text-v1"


class MemoryExistingItem(BaseModel):
    """propose 时前端上传的比对库快照（本机 items 的精简版）。"""
    id: str = ""
    status: str = ""  # active | pending | rejected（archived 可不传）
    fact_text: str = ""
    source_quote: str = ""


class MemoryProposeRequest(BaseModel):
    """
    POST /api/memory/propose
    独立抽取请求：不走人格圆桌；结果不落盘，由前端写入申请单。
    """
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    user_text: str = ""  # 本段用户原话（如 userTextSinceLastAssistant）
    segment_hash: str = ""  # 幂等用，原样回传
    memory_enabled: bool = False
    # 比对库：至少 active + pending + rejected
    existing: list[MemoryExistingItem] = []


