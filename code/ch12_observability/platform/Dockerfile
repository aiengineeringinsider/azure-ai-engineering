# syntax=docker/dockerfile:1.7
# Project 5 evaluation job image. Build from code/:
#   az acr build -r $ACR -t evalplatform:1.0.0 -f ch12_observability/platform/Dockerfile .
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY ch12_observability/platform/requirements.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /tmp/requirements.txt

FROM python:3.12-slim
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system app && useradd --system --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /srv
COPY ch09_rag/__init__.py ch09_rag/
COPY ch09_rag/evaluation/ ch09_rag/evaluation/
COPY ch12_observability/ ch12_observability/
USER app
CMD ["python", "-m", "ch12_observability.platform.job", "--help"]
