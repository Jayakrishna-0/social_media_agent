# ---- Stage 1: build the React web app (frontend/dist) ----

FROM node:22-slim AS ui

WORKDIR /ui

COPY frontend/package.json frontend/package-lock.json ./

RUN npm ci

COPY frontend/ ./

RUN npm run build
 
# ---- Stage 2: Python API that serves the built web app ----

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \

    PIP_NO_CACHE_DIR=1 \

    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
 
# curl is used by Coolify's health check

RUN apt-get update && apt-get install -y --no-install-recommends curl \
&& rm -rf /var/lib/apt/lists/*
 
# Install Python packages first so this layer is cached between code changes

COPY requirements.txt .

RUN pip install -r requirements.txt
 
# App code, then the built web app from stage 1

COPY . .

COPY --from=ui /ui/dist ./frontend/dist
 
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
 
