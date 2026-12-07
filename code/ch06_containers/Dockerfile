# syntax=docker/dockerfile:1.7
# Build from the code/ folder:  docker build -f ch06_containers/Dockerfile -t rag-api:dev .
ARG PYTHON_VERSION=3.12

# ---------- stage 1: build wheels and a virtual environment ----------
FROM python:${PYTHON_VERSION}-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY ch06_containers/requirements-api.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /tmp/requirements.txt

# ---------- stage 2: minimal runtime ----------
FROM python:${PYTHON_VERSION}-slim AS runtime
ARG APP_VERSION=dev
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    APP_VERSION=${APP_VERSION} PORT=8000 WEB_CONCURRENCY=2
LABEL org.opencontainers.image.title="rag-api" \
      org.opencontainers.image.version="${APP_VERSION}"
RUN groupadd --system app && useradd --system --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /srv
COPY common/ common/
COPY ch06_containers/__init__.py ch06_containers/__init__.py
COPY ch06_containers/rag_api/ ch06_containers/rag_api/
COPY ch06_containers/reindex_job.py ch06_containers/reindex_job.py
USER app
EXPOSE 8000
# Docker-level check for local runs; Container Apps and AKS use their own probes.
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz',timeout=2)"]
# exec form: uvicorn is PID 1 and receives SIGTERM directly for graceful shutdown
CMD ["sh", "-c", "exec uvicorn ch06_containers.rag_api.main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY} --timeout-graceful-shutdown 20"]
