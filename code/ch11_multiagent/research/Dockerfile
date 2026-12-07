# syntax=docker/dockerfile:1.7
# Project 2 image (API and worker job). Build from code/:
#   az acr build -r $ACR -t research:1.0.0 -f ch11_multiagent/research/Dockerfile .
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY ch11_multiagent/research/requirements.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /tmp/requirements.txt

FROM python:3.12-slim
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system app && useradd --system --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /srv
COPY common/ common/
COPY ch09_rag/__init__.py ch09_rag/retrieval.py ch09_rag/
COPY ch10_agents/__init__.py ch10_agents/agent_app.py ch10_agents/policy.py ch10_agents/memory.py ch10_agents/
COPY ch11_multiagent/ ch11_multiagent/
USER app
CMD ["python", "-m", "ch11_multiagent.research.worker"]
