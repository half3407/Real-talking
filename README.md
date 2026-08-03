---
title: Real Talking
colorFrom: pink
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Real Talking 

和 AI 进行深度"真心话"对话的小项目。用户倾诉,AI 倾听并给建议。

- 后端:FastAPI(把消息流式转发给大模型)
- 前端:Vue3 + Vite
- 大模型:BYOK(用户自带 key),OpenAI 兼容接口,默认 DeepSeek
- **Hugging Face Space**：Docker 使用轻量依赖（不含本地 embedding/Chroma），**圆桌聊天可用**；知识库 RAG 在 Space 上会自动降级跳过。本地完整 RAG 请 `pip install -r requirements.txt` 并 seed。

## 怎么跑起来(第一步:单人格流式对话)

### 1. 启动后端

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1      # Windows PowerShell
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

后端会跑在 http://localhost:8000

### 2. 启动前端(另开一个终端)

```powershell
cd frontend
npm install
npm run dev
```

打开终端里显示的地址(默认 http://localhost:5173)。

### 3. 开聊

在页面上方填入你的 DeepSeek API key(到 https://platform.deepseek.com 申请)。

用法：

1. 在输入框像写日记一样写下想法，**Enter 只保存你的话**（不会自动叫 AI）。
2. **点击某个人格卡片**，才会请这位根据当前记录回复（点谁谁说）。
3. 不输入也可以再点同一张卡，请他**继续深入**；你再发新消息后，深入计数会重置。
4. **空对话**时点卡片：前端本地随机开场（自我介绍 + 邀请你先说），**不调用模型、不耗 token**。

## 账号（可选）

- **游客**：不登录也能聊，对话与记忆存在本机。
- **注册/登录**：对话与记忆同步到服务端 SQLite（`backend/data/app.db`），换浏览器可续。
- **API key 仍只在本机**，不会上传。
- 登录后若本机有旧数据，可选择合并导入账号。

```powershell
# 后端需安装账号依赖
cd backend
pip install -r requirements.txt
# 生产请设置环境变量 AUTH_SECRET（足够长的随机串）
```

## 安全须知

- 你的 API key 只存在浏览器本机(localStorage),后端只是临时转发、用完即弃,**不存数据库、不打印日志**。
- 真实的 `.env` 文件**绝不要提交到 git**(已在 `.gitignore` 里忽略)。
- 账号密码仅存 bcrypt 哈希；JWT 密钥请用 `AUTH_SECRET` 配置。
