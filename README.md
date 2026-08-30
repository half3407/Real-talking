---
title: Real Talking
colorFrom: pink
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Real Talking

多人格「真心话」圆桌。像写日记一样碎碎念，**Enter 只记账**；想听谁说，**点谁的卡片**。

- 后端：FastAPI（拼人设 / 记忆 / 可选流程，流式转发给大模型）
- 前端：Vue3 + Vite
- 大模型：BYOK（用户自带 key），OpenAI 兼容接口，默认 `deepseek-v4-flash`
- 演示：[Hugging Face Space](https://ha1f-real-talking.hf.space)（轻量 Docker，**圆桌可聊**；本地 embedding/Chroma 会降级跳过）

本地完整知识库请用 `requirements.txt` 并 seed，见下文。

## 圆桌里有谁

| 人格 | 分工 |
|------|------|
| 小暖 | 先共情，挖你忽略的善意 |
| Dr.Vito | 看防御与重复模式；悬停可选诊疗结构 |
| 毛探长 | 抓叙事破绽与省略 |
| Mercer | 把时间、精力做成选项表 |
| 强哥 | 大白话、先损后帮，落到行动 |
| 狗头军师 | 恋爱与关系参谋；悬停可选参谋流程 |

## 怎么跑起来

### 1. 启动后端

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1      # Windows PowerShell
# Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

后端会跑在 http://localhost:8000

### 2. 启动前端（另开一个终端）

```powershell
cd frontend
npm install
npm run dev
```

打开终端里显示的地址（默认 http://localhost:5173）。

### 3. 开聊

在页面上方填入你的 DeepSeek API key（到 https://platform.deepseek.com 申请）。  
默认模型是 `deepseek-v4-flash`，也可选 `deepseek-v4-pro`，或填任意 OpenAI 兼容模型名。

用法：

1. 在输入框像写日记一样写下想法，**Enter 只保存你的话**（不会自动叫 AI）。
2. **点击某个人格卡片**，才会请这位根据当前记录回复（点谁谁说）。
3. 不输入也可以再点同一张卡，请他**继续深入**；你再发新消息后，深入计数会重置。
4. **空对话**时点卡片：前端本地随机开场（自我介绍 + 邀请你先说），**不调用模型、不耗 token**。
5. Vito / 狗头军师：直接点卡片是随便聊；**悬停卡片**可选「绝活」（结构化流程，回复更长、也更慢）。

左侧可切换多段对话。

## 记忆与知识库（可选）

- **记忆**：左侧「我 → 记忆」。开关打开后，点卡会并行抽出申请，**你确认后**才写入，并在之后的对话里注入。关开关只停抽取和注入，已保存的条目还在。
- **知识库（仅本地完整依赖）**：模型需要时会检索 `data/knowledge_seed.md` 切块后的向量库。Space / 轻量 Docker 没有 Chroma，聊天仍可用。

```powershell
cd backend
python scripts/seed_rag.py
```

首次 seed 会下载本地 embedding 模型。

## 账号（可选）

- **游客**：不登录也能聊，对话与记忆存在本机。
- **注册/登录**：对话与记忆同步到服务端 SQLite（`backend/data/app.db`），换浏览器可续。登录后可设显示名和头像，人格会用这个名字称呼你。
- **API key 仍只在本机**，不会上传。
- 登录后若本机有旧数据，可选择合并导入账号。

```powershell
# 账号依赖已包含在 requirements.txt
# 生产请设置环境变量 AUTH_SECRET（足够长的随机串）
```

## Docker

仓库里的 Dockerfile 固定轻量依赖（`requirements-space.txt`），给 Hugging Face Space 用：圆桌可聊，不含本地 RAG。

```powershell
docker build -t real-talking .
docker run -p 7860:7860 -e AUTH_SECRET=please-change-me real-talking
```

打开 http://localhost:7860 。

## 测试

```powershell
cd backend
pip install -r requirements-dev.txt
pytest
```

## 安全须知

- 你的 API key 只存在浏览器本机（localStorage），后端只是临时转发、用完即弃，**不存数据库、不打印日志**。
- 真实的 `.env` 文件**绝不要提交到 git**（已在 `.gitignore` 里忽略）。
- 账号密码仅存 bcrypt 哈希；JWT 密钥请用 `AUTH_SECRET` 配置。
