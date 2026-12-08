# 文件名称：Dockerfile | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：监控服务镜像；注意：本机指标属于容器命名空间。
FROM node:24-alpine AS ui
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY static ./static
COPY --from=ui /build/static/ui ./static/ui
RUN useradd -u 10001 -m cactix && mkdir /app/data && chown cactix /app/data
USER cactix
EXPOSE 8940
CMD ["uvicorn","app:create_app","--factory","--host","0.0.0.0","--port","8940","--workers","1"]
