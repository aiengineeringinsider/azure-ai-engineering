# syntax=docker/dockerfile:1.7
# Project 1 image. Build from code/:  az acr build -r $ACR -t rag-chatbot:1.0.0 -f ch09_rag/Dockerfile .
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY ch09_rag/requirements-api.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /tmp/requirements.txt

FROM python:3.12-slim
ARG APP_VERSION=dev
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_VERSION=${APP_VERSION}
RUN groupadd --system app && useradd --system --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /srv
COPY common/ common/
COPY ch08_ingestion/__init__.py ch08_ingestion/chunking.py ch08_ingestion/cache.py ch08_ingestion/
COPY ch09_rag/__init__.py ch09_rag/retrieval.py ch09_rag/prompting.py ch09_rag/
COPY ch09_rag/app/ ch09_rag/app/
USER app
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn ch09_rag.app.main:app --host 0.0.0.0 --port 8000 --workers 2 --timeout-graceful-shutdown 20"]
