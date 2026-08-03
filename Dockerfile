# ---- 第一阶段:用 Node 构建前端 ----
FROM node:20-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

# ---- 第二阶段:Python 后端 + 前端静态产物 ----
# HF Space 默认用轻量依赖（requirements-space.txt），避免 chromadb/torch 构建失败。
# 本地若要完整 RAG 镜像，可: docker build --build-arg REQ_FILE=requirements.txt .
FROM python:3.12-slim
WORKDIR /app
ARG REQ_FILE=requirements-space.txt
COPY backend/requirements-space.txt backend/requirements.txt ./
RUN pip install --no-cache-dir -r ${REQ_FILE}
COPY backend/ ./
COPY --from=frontend /app/frontend/dist ./static
ENV PORT=7860
# 标记：Space 上 RAG 可选降级
ENV RT_LIGHT_RAG=1
EXPOSE 7860
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT}"]
