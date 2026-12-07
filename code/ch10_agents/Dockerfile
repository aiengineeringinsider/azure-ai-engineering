# syntax=docker/dockerfile:1.7
# One image, two apps (the command differs per Container App). Build from code/:
#   az acr build -r $ACR -t opspilot:1.0.0 -f ch10_agents/Dockerfile .
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY ch10_agents/requirements-agent.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /tmp/requirements.txt

FROM python:3.12-slim
ARG APP_VERSION=dev
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_VERSION=${APP_VERSION}
RUN groupadd --system app && useradd --system --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /srv
COPY common/ common/
COPY ch10_agents/ ch10_agents/
USER app
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn ch10_agents.agent_app:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 20"]
