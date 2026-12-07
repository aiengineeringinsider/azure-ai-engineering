"""Capstone: a secure, monitored, enterprise AI agent on Azure.

The capstone does not invent a new agent. It composes what the book built and proves the
pieces work together: the Chapter 10 operations agent (MCP tools, memory, policy middleware,
human approval), behind the Chapter 14 guardrails (input, shields, output, audit) and a
per-user rate limit, with Chapter 12 telemetry, deployed by the Chapter 13 pipelines into
the Chapter 14 private network.

POST /v1/chat        {message, session_id?}                 -> guarded agent turn
POST /v1/approvals   {session_id, approval_id, approve}     -> guarded resume
GET  /healthz                                               -> liveness (no dependencies)
GET  /readyz                                                -> readiness (agent runtime built)
"""
from __future__ import annotations

import os
from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException
from opentelemetry import trace

from ch10_agents import agent_app
from ch10_agents.agent_app import ApprovalIn, ChatIn, ChatOut, current_caller
from ch10_agents.policy import Caller
from ch14_security.api_guard import TokenBucket
from ch14_security.audit.log import AuditEvent
from ch14_security.guardrails.pipeline import Guardrails

SERVICE, VERSION = "capstone-opspilot", os.getenv("APP_VERSION", "0.0.0-dev")
BLOCKED = "I can't help with that request. If you think this is a mistake, contact support with the request ID."
WITHHELD = "The answer was withheld by a safety check. Contact support with the request ID."


@lru_cache
def guardrails() -> Guardrails:  # pragma: no cover - production wiring
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import ContainerClient

    from ch14_security.audit.log import AppendBlobSink, AuditLog
    from ch14_security.guardrails.output import OutputPolicy
    from ch14_security.guardrails.shields import PromptShields, entra_token
    cred = DefaultAzureCredential()
    sink = AppendBlobSink(ContainerClient(os.environ["AUDIT_ACCOUNT_URL"], "audit", credential=cred))
    hosts = frozenset(os.getenv("ALLOWED_LINK_HOSTS", "learn.microsoft.com").split(","))
    return Guardrails(PromptShields(os.environ["FOUNDRY_ENDPOINT"], entra_token(cred)),
                      OutputPolicy(hosts, canaries=tuple(filter(None, [os.getenv("PROMPT_CANARY")]))),
                      AuditLog(sink, os.environ["AUDIT_HMAC_KEY"].encode()))


@lru_cache
def limiter() -> TokenBucket:
    return TokenBucket(rate_per_min=float(os.getenv("USER_RPM", "20")), burst=int(os.getenv("USER_BURST", "5")))


def get_guardrails() -> Guardrails:
    return guardrails()


def get_limiter() -> TokenBucket:
    return limiter()


def create_app() -> FastAPI:
    if os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):          # pragma: no cover - needs Azure
        from ch12_observability.llmops.telemetry import setup_telemetry
        setup_telemetry(SERVICE, VERSION)
    return FastAPI(title="Capstone: secure OpsPilot", version=VERSION)


app = create_app()


def _guard_output(out: ChatOut, g: Guardrails, caller: Caller) -> ChatOut:
    v = g.check_output(out.text, actor=caller.oid, resource=out.session_id)
    out.text = v.text if v.allowed else WITHHELD
    return out


@app.get("/healthz")
def healthz():
    return {"status": "ok", "version": VERSION}


@app.get("/readyz")
def readyz(rt=Depends(agent_app.get_runtime)):
    return {"status": "ready", "agent": rt[0].name or "opspilot"}


@app.post("/v1/chat", response_model=ChatOut)
async def chat(req: ChatIn, caller: Caller = Depends(current_caller), rt=Depends(agent_app.get_runtime),
               g: Guardrails = Depends(get_guardrails), rl: TokenBucket = Depends(get_limiter)):
    if not rl.allow(caller.oid):
        raise HTTPException(429, "too many requests", headers={"Retry-After": "10"})
    v = g.check_input(req.message, actor=caller.oid, resource=req.session_id or "new")
    if not v.allowed:
        trace_id = format(trace.get_current_span().get_span_context().trace_id, "032x")
        return ChatOut(session_id=req.session_id or "none", text=BLOCKED, trace_id=trace_id)
    agent, repo = rt
    session = agent_app._open_session(agent, repo, req.session_id, caller)
    if session.state.get("pending"):
        raise HTTPException(409, "approve or reject the pending action first")
    out = await agent_app._run(agent, repo, session, caller, v.text)
    return _guard_output(out, g, caller)


@app.post("/v1/approvals", response_model=ChatOut)
async def approve(req: ApprovalIn, caller: Caller = Depends(current_caller), rt=Depends(agent_app.get_runtime),
                  g: Guardrails = Depends(get_guardrails)):
    out = await agent_app.approve(req, caller, rt)            # ownership and pending checks from Chapter 10
    g.audit.append(AuditEvent(action="review.approve" if req.approve else "review.reject", actor=caller.oid,
                              resource=req.session_id, decision="approve" if req.approve else "reject",
                              layer="human", reason=f"approval {req.approval_id}"))
    return _guard_output(out, g, caller)
