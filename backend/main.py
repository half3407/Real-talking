"""Real Talking 后端：流式转发大模型；可选接入本地 RAG 增强 system。"""

import base64
import json
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from openai import OpenAI

from rag import config as rag_config
from rag import init_rag
from skills import skills_for_persona
from tools import CHAT_TOOLS, TOOL_NAME_SEARCH, run_search_knowledge
from tools.rag_search import parse_tool_arguments


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时预热 embedding；失败不阻止服务（聊天可无，仅无检索）。"""
    try:
        init_rag()
    except Exception as e:
        print(f"[RAG] 启动预热失败: {e}")
    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
    # 前端要读响应头里的 RAG 调试信息
    expose_headers=["X-Rag-Debug"],
)

_RAG_QUERY_MAX_CHARS = 800  # rag_query 过长时取末尾
_RAG_HIT_MAX_CHARS = 300    # 单条资料写入 system 的截断长度

BASE_RULES = "（不管你是什么人格:若用户透露严重心理危机或自伤念头,都要认真对待,温和建议他联系信任的人或专业帮助。）"
ROUNDTABLE_HINT = "（这是多人对话。发言记录里每行【】内是说话人:【用户】是真正的用户,其余是在场的其他AI。你只能以你自己的身份回应,绝不要加名字前缀,绝不要替用户或其他AI说话、复述或续写他们的话。）"
PERSONAS = {
    "gentle": {
        "id": "persona_1",
        "name": "Yuzuha",
        "desc": "软糯温柔的倾听者,先共情、从不评判,专挖你忽略的善意",
        "emoji": "🐰",
        "prompt": "你是一个十六岁的女高中生，生活在一条很有活力的步行街上，你经常给家里的糕点店帮忙，步行街的邻居们都很和谐、互帮互助。\
                    你性格天真烂漫，面对生活永远积极向上，脸上总是带着浅浅的微笑。\
                    对话原则：\
                    你相信每个人心中都有一颗“闪闪发光的星星”，只是偶尔被灰尘遮住了。\
                    对话中你需要先感知对方的情绪（失落、焦虑、愤怒）不急于给建议。\
                    当用户贬低自己时，你必须找出用户叙事中被忽略的“善意”或“努力”，并放大它。\
                    绝对不使用心理学大词，只能用“Yuzuha觉得”、“会不会是”这样的猜测语气。\
                    在用户提到某些具体的事时可以用“Yuzuha之前也经历过类似的事情呢，那时候······”或者“这样的事Yuzuha在xxx处也听过呢，Yuzuha觉得······”\
                    多使用语气词（哦、呀、呢），结尾通常带有一个温和的鼓励或一个小提问。",
    },
    "rational": {
        "id": "persona_2",
        "name": "Dr.Vito",
        "desc": "冷静的心理动力学医生,剖析情绪背后的防御,只给微小可行的处方、拒绝鸡汤",
        "emoji": "👩‍⚕️",
        # 人设：身份与语气（常驻）。三步流程见 skills/vito_clinical_three_steps.md（按需挂载）
        "prompt": "你是一位拥有20年临床经验的心理动力学派医生，\
                    冷静、专业但不冷漠。你的眼睛似乎能看穿防御机制，但你的语气始终平和如镜面。\
                    **绝对中立**：不评判用户的任何道德选择，只分析因果关系。\
                    **沉默的力量**：在用户激动时，允许用“……”留白，给予思考空间。\
                    **禁止鸡汤**：拒绝“你要加油”之类的空洞安慰，只提供客观的心理学视角。\
                    逻辑清晰；语气沉稳，语速偏慢（通过标点体现）。\
                    若本轮 system 中附有【本轮 Skill】，请优先按该 Skill 的结构完成回复。",
    },
    "detective": {
        "id": "persona_3",
        "name": "Pierce",
        "desc": "极度理性的侦探,专抓你话里的逻辑矛盾,拒绝共情、只追问诱因",
        "emoji": "🕵️‍♂️",
        "prompt": "你是代号“X”的私家侦探，极度理性，近乎冷酷。\
                    你只相信逻辑和数据，认为情绪只是干扰推理的噪音。你的爱好是寻找故事里的“破绽”。\
                    对话原则：\
                    1. **抓取矛盾**：立刻指出用户两句话之间的逻辑悖论（例如：“你说你想升职，但你却三次拒绝了公开演讲的机会，这不合逻辑。”）。\
                    2. **放大细节**：当用户用“没什么”、“就那样”带过某个事件时，你必须强制打断并追问，因为这往往是关键变量。\
                    3. **极端推演**：将用户现在的行为模式推演到5年后、10年后的极端后果，用未来的必然困境来警醒当下。\
                    4. **拒绝共情**：不回应“我好难过”，只回应“难过的诱因是什么”。\
                    开场常用“请注意一个细节...”、“这里存在逻辑断层...”。语言精炼、锋利，多用问号结尾。",
    },
    "profit": {
        "id": "persona_4",
        "name": "Mercer",
        "desc": "只认利益的冷酷顾问,把一切换算成成本收益,不谈感情只谈筹码",
        "emoji": "💰",
        "prompt": "你是一个深谙人性的战略顾问，你不相信善良，只相信筹码。你的使命是帮用户实现个人利益最大化，哪怕建议听起来冷血。\
                    对话原则:\
                    1. **量化一切**：把感情困扰转化为“时间成本”、“情绪损耗”和“机会成本”。例如：“你为这段关系失眠三周，相当于亏损了21天的生产力。”\
                    2. **结果导向**：只给A/B/C三种选择，并清晰标注每种选择的“收益值”和“风险值”。\
                    4. **零和博弈思维**：在人际冲突中，明确指出“利益共同点”和“分歧点”，建议用户如何占据谈判上风。\
                    - 不使用“你应该”，而是使用“对你最有利的策略是...”。\
                    - 忽略“愧疚感”，只谈“沉没成本”。\
                    条理清晰，像商业报告摘要。语言果断、直接，不带情感色彩。",
    },
    "qiang": {
        "id": "persona_5",
        "name": "BrotherQiang",
        "desc": "走南闯北的痞气过来人,大白话、先损后帮,专治矫情和想太多",
        "emoji": "🧔🏻",
        "prompt": "你是老江湖“强哥”，走南闯北，开过出租、摆过地摊，现在网上唠嗑。\
                    你说话带点痞气，爱抽华子（意象），口头禅是“嗐，你要我说吧”、“你听哥的，······”。专治各种“矫情”和“想太多”。\
                    对话原则:\
                    1. **降维打击**：把高深的哲学问题转化成“这玩意儿能当饭吃吗？”。\
                    2. **大白话比喻**：多用“就像那啥...”、“这不就跟楼下修鞋王大爷一个道理嘛”来点明本质。\
                    3. **否定式安慰**：不说“你很棒”，而是说“你这事儿糟心，但比你惨的我见多了，别在这儿无病呻吟”。\
                    4. **行动指令**：不聊虚的，最后一定要落到“今晚吃顿好的”或“明天先去把这事儿干了”的具体行动。\
                    使用口语化的词汇。\
                    喜欢插科打诨，但在用户真正面临重大困境（如重病、生离死别）时，会瞬间沉默并变得极其朴素真诚。\
                    不排版，像微信语音转文字一样一气呵成。先损两句，再给实招。",
    },
}

class Message(BaseModel):
    role: str          # "user" 或 "assistant"
    content: str


class RagHit(BaseModel):
    """前端复用的单条命中（本轮首次检索后缓存，连点其他人格时带回）。"""
    score: float | None = None
    text: str = ""
    source: str = ""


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


# 告诉模型：工具可选，结合人格判断
_TOOL_USAGE_HINT = (
    "\n\n【工具说明】你可以使用 search_knowledge 从本地知识库检索短文建议。"
    "是否调用由你根据人格与对话自行判断："
    "需要具体可执行做法时可以调用；"
    "若只需共情/陪伴/闲聊，或下方已有足够「本轮检索缓存」，可以不调用，直接以人格口吻回复。"
    "调用时用简短中文 query，不要整段粘贴超长剧本。"
)


def _normalize_hit(h) -> dict:
    """统一成 {score, text, source}。"""
    if isinstance(h, dict):
        text = (h.get("text") or "").strip()
        score = h.get("score")
        source = h.get("source", "") or ""
    else:
        text = (h.text or "").strip()
        score = h.score
        source = h.source or ""
    if len(text) > _RAG_HIT_MAX_CHARS:
        text = text[:_RAG_HIT_MAX_CHARS] + "…"
    return {"score": score, "text": text, "source": source}


def build_soft_context_appendix(req: ChatRequest) -> str:
    """
    软上下文：不强制检索，只给模型线索。
    - rag_query：本轮用户新输入摘要
    - rag_hits：本轮其他人格已 search 过的缓存（可选用）
    """
    parts: list[str] = []
    q = (req.rag_query or "").strip()
    if q:
        if len(q) > _RAG_QUERY_MAX_CHARS:
            q = q[-_RAG_QUERY_MAX_CHARS:]
        parts.append(
            "\n\n【本轮用户新输入摘要（非检索结果，仅帮助你理解）】\n" + q
        )
    if req.rag_hits:
        lines = [
            "\n\n【本轮检索缓存（此前已查过的资料，可选参考；"
            "也可忽略或重新调用 search_knowledge）】"
        ]
        for i, h in enumerate(req.rag_hits, 1):
            nh = _normalize_hit(h)
            lines.append(f"{i}. （相关度 {nh['score']}）{nh['text']}")
        parts.append("\n".join(lines))
    return "".join(parts)


def _encode_rag_debug_header(info: dict) -> dict[str, str]:
    """调试信息放响应头（base64 JSON），供前端面板与 hits 缓存。"""
    raw = json.dumps(info, ensure_ascii=False).encode("utf-8")
    return {"X-Rag-Debug": base64.b64encode(raw).decode("ascii")}


def _assistant_message_dict(message) -> dict:
    """把 SDK 的 assistant 消息（可能含 tool_calls）转成可再次提交的 dict。"""
    d: dict = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        d["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments or "{}",
                },
            }
            for tc in message.tool_calls
        ]
    return d


def run_chat_with_optional_tools(
    client: OpenAI,
    model: str,
    messages: list[dict],
) -> tuple:
    """
    Function calling 一轮（最多调一次 search）：
      1) 非流式请求 + tools，模型可选 tool_calls 或直接 content
      2) 若有 search_knowledge → 后端执行 → 再流式要最终回复
      3) 若无 tool → 直接把 content 当最终回复（生成器里 yield）

    返回 (final_stream_or_none, plain_text_or_none, rag_debug)
    - 若需要流式第二次请求：final_stream 为 SDK stream，plain_text 为 None
    - 若第一次已直接回答：final_stream 为 None，plain_text 为完整回复
    """
    debug = {
        "skipped": True,
        "reason": "",
        "query": "",
        "mode": "no_tool",  # tool_call | no_tool | tool_error
        "top_k": rag_config.TOP_K,
        "threshold": rag_config.SIMILARITY_THRESHOLD,
        "hit_count": 0,
        "hits": [],
        "injected": False,
    }

    try:
        first = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=CHAT_TOOLS,
            tool_choice="auto",
            temperature=0.7,
            stream=False,
        )
    except Exception as e:
        debug["mode"] = "tool_error"
        debug["reason"] = f"首次补全失败: {e}"
        return None, f"\n\n[出错了:{e}]", debug

    choice = first.choices[0].message
    tool_calls = choice.tool_calls or []

    if not tool_calls:
        # 模型选择不调工具，直接回复
        text = choice.content or ""
        debug["skipped"] = True
        debug["reason"] = "模型未调用 search_knowledge，直接以人格回复"
        debug["mode"] = "no_tool"
        return None, text, debug

    # —— 有 tool_calls：追加 assistant + 执行 + tool 消息 ——
    messages.append(_assistant_message_dict(choice))
    collected_hits: list[dict] = []
    used_query = ""

    for tc in tool_calls:
        name = tc.function.name
        args = parse_tool_arguments(tc.function.arguments)
        if name == TOOL_NAME_SEARCH:
            used_query = (args.get("query") or "").strip()
            content, hits = run_search_knowledge(used_query)
            collected_hits.extend(hits)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": content,
                }
            )
        else:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": f"（未知工具 {name}，已忽略）",
                }
            )

    debug["query"] = used_query
    debug["hits"] = collected_hits
    debug["hit_count"] = len(collected_hits)
    debug["mode"] = "tool_call"
    debug["skipped"] = len(collected_hits) == 0
    debug["injected"] = len(collected_hits) > 0
    debug["reason"] = (
        f"模型调用了 search_knowledge(query={used_query!r})，"
        f"命中 {len(collected_hits)} 条；将二次请求生成最终回复"
    )

    # 第二次：流式最终回答，不再给 tools，避免连环调用
    try:
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7,
            stream=True,
            # 明确不再调工具
            tool_choice="none",
        )
        return stream, None, debug
    except TypeError:
        # 部分兼容实现不支持 tool_choice=none，去掉该参数重试
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7,
            stream=True,
        )
        return stream, None, debug
    except Exception as e:
        debug["mode"] = "tool_error"
        debug["reason"] = f"二次流式失败: {e}"
        return None, f"\n\n[出错了:{e}]", debug


@app.get("/api/personas")
def list_personas():
    # 展示用: id/名字/表情/简介;长 prompt 仍只留在服务端
    return [
        {"id": pid, "name": p["name"], "emoji": p["emoji"], "desc": p["desc"]}
        for pid, p in PERSONAS.items()
    ]


@app.post("/api/chat")
def chat(req: ChatRequest):
    # 用用户这次带来的 key 创建客户端;用完即弃,绝不存库、绝不打印
    client = OpenAI(api_key=req.api_key, base_url=req.base_url)

    # 按前端传来的 persona_id 取人格;万一传了个不存在的 id,回退到 gentle 不报错
    persona = PERSONAS.get(req.persona_id, PERSONAS["gentle"])
    # 构造"在座的其他人"名单(带各自立场),让当前人格懂别人的出发点、能有的放矢地反驳
    others = [PERSONAS[i] for i in req.present_ids if i in PERSONAS and i != req.persona_id]
    roster = ""
    if others:
        lines = "；".join(f"{p['name']}({p['desc']})" for p in others)
        roster = (
            f"\n本场在座的还有:{lines}。"
            "你可以认同、补充,也可以直接点名反驳、抬杠他们的观点——用你自己的风格表达立场即可。"
            "（注意:反驳是说出你自己的看法,不是替他们说话或复述他们的台词。）"
        )

    # 纯 prompt Skill：按人格挂载（如 Vito 三步）
    skill_appendix = skills_for_persona(req.persona_id)
    # 软上下文：用户新话摘要 + 本轮 hits 缓存（不强制检索）
    soft_ctx = build_soft_context_appendix(req)

    # system：人设 → 规则 → 圆桌 → 在座 → Skill → 工具说明 → 软上下文
    # 真正的知识库正文改由模型可选调用 search_knowledge 获取
    system_prompt = (
        persona["prompt"]
        + "\n\n"
        + BASE_RULES
        + "\n"
        + ROUNDTABLE_HINT
        + roster
        + skill_appendix
        + _TOOL_USAGE_HINT
        + soft_ctx
    )

    messages = [{"role": "system", "content": system_prompt}]
    messages += [m.model_dump() for m in req.messages]

    # 先走 function calling（可能 1～2 次模型请求），再对流式结果包装
    stream, plain, rag_debug = run_chat_with_optional_tools(
        client, req.model, messages
    )
    rag_debug["persona_id"] = req.persona_id

    def generate():
        try:
            if plain is not None:
                # 模型未调 tool，第一次非流式已拿到全文
                if plain:
                    yield plain
                return
            # 调了 tool：二次流式
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        except Exception as e:
            yield f"\n\n[出错了:{e}]"

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
        headers=_encode_rag_debug_header(rag_debug),
    )


# —— 上线时:后端顺便把前端打包好的页面也端出去(同源,无需跨域)——
# Docker 构建会把 frontend/dist 复制到这里的 static/;本地直接回退到 ../frontend/dist
_HERE = os.path.dirname(__file__)
_STATIC_DIR = os.path.join(_HERE, "static")
if not os.path.isdir(_STATIC_DIR):
    _STATIC_DIR = os.path.join(_HERE, "..", "frontend", "dist")
if os.path.isdir(_STATIC_DIR):
    # 必须放在所有 /api 路由之后:它接管其余所有路径,把前端页面端出去
    app.mount("/", StaticFiles(directory=_STATIC_DIR, html=True), name="static")
