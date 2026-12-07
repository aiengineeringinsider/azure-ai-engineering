"""Project 5: targets the platform can evaluate.

Every target returns the same Observation, so metrics, gates, and reports do not care
whether the system under test is a RAG API, a Foundry agent, or a scripted fake.
Evaluation traffic carries a request ID that starts with 'eval-' so dashboards can
exclude it from production numbers, and so a failed item links straight to its trace."""
import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx


@dataclass
class Observation:
    answer: str
    citations: list[str] = field(default_factory=list)       # source keys the answer cites
    tool_calls: list[dict] = field(default_factory=list)     # {"name": str, "ok": bool}
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    latency_ms: float = 0.0
    trace_id: str = ""
    error: str = ""


class Target(Protocol):
    async def ask(self, question: str, request_id: str) -> Observation: ...


def expand(value: str) -> str:
    """Replace ${VAR} with environment values; fail loudly when one is missing."""
    return re.sub(r"\$\{(\w+)\}", lambda m: os.environ[m.group(1)], value)


class HttpRagTarget:
    """Project 1's /chat API, called with an Entra token like any other client."""

    def __init__(self, url: str, scope: str, credential, model: str = "", timeout: float = 60.0):
        self.url, self.scope, self.cred, self.model = expand(url), expand(scope), credential, expand(model)
        self.http = httpx.AsyncClient(timeout=timeout)

    async def ask(self, question: str, request_id: str) -> Observation:
        token = (await asyncio.to_thread(self.cred.get_token, self.scope)).token
        t0 = time.perf_counter()
        try:
            r = await self.http.post(self.url, json={"question": question},
                                     headers={"Authorization": f"Bearer {token}", "x-request-id": request_id})
            r.raise_for_status()
        except httpx.HTTPError as exc:
            return Observation("", error=f"{type(exc).__name__}: {exc}"[:300],
                               latency_ms=(time.perf_counter() - t0) * 1000)
        body = r.json()
        return Observation(answer=body["answer"], citations=[c["section"].split(" > ")[-1] for c in body["citations"]],
                           input_tokens=body["usage"].get("input_tokens", 0),
                           output_tokens=body["usage"].get("output_tokens", 0), model=self.model,
                           latency_ms=(time.perf_counter() - t0) * 1000, trace_id=body.get("trace_id", ""))


class FoundryAgentTarget:
    """A Foundry Agent Service agent, called through the project's OpenAI client.
    Approval requests are never approved by the evaluator: the item records them as
    tool calls that stopped for approval, which is the behavior under test."""

    def __init__(self, openai_client, agent_name: str):
        self.openai, self.agent = openai_client, agent_name

    async def ask(self, question: str, request_id: str) -> Observation:
        t0 = time.perf_counter()
        try:
            resp = await asyncio.to_thread(
                self.openai.responses.create, input=question,
                extra_body={"agent_reference": {"name": self.agent, "type": "agent_reference"}},
                metadata={"request_id": request_id, "synthetic": "true"})
        except Exception as exc:                                     # the SDK raises many types
            return Observation("", error=f"{type(exc).__name__}: {exc}"[:300],
                               latency_ms=(time.perf_counter() - t0) * 1000)
        calls = []
        for item in resp.output:
            if item.type == "mcp_call":
                calls.append({"name": item.name, "ok": not getattr(item, "error", None)})
            elif item.type == "mcp_approval_request":
                calls.append({"name": item.name, "ok": True, "pending_approval": True})
            elif item.type == "function_call":
                calls.append({"name": item.name, "ok": True})
        return Observation(answer=resp.output_text or "", tool_calls=calls, model=resp.model,
                           input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens,
                           latency_ms=(time.perf_counter() - t0) * 1000)


def build_target(spec: dict, credential=None, openai_client=None) -> Target:
    if spec["kind"] == "http":
        return HttpRagTarget(spec["url"], spec["scope"], credential, model=spec.get("model", ""))
    if spec["kind"] == "foundry_agent":
        return FoundryAgentTarget(openai_client, spec["agent_name"])
    raise ValueError(f"unknown target kind {spec['kind']}")
