"""Tool authorization, argument validation, budgets, and audit for agent tool calls.

The model *proposes* tool calls; this module *decides* whether they run. It is
implemented as Agent Framework function middleware, so it sits between the model's
function-call output and the tool itself, for local tools and MCP tools alike.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from agent_framework import FunctionInvocationContext, function_middleware
from opentelemetry import trace

log = logging.getLogger("agent.audit")
tracer = trace.get_tracer("ch10.agent")

Validator = Callable[[Mapping[str, Any]], str | None]   # returns a reason to refuse, or None


@dataclass(frozen=True)
class ToolRule:
    risk: Literal["read", "write"]
    roles: frozenset[str] = frozenset()        # caller needs at least one (empty: any user)
    validate: Validator | None = None


@dataclass
class RunBudget:
    """Per-run limits, created fresh for every user turn."""
    max_tool_calls: int = 8
    max_writes: int = 1
    calls: int = 0
    writes: int = 0


@dataclass(frozen=True)
class Caller:
    oid: str
    roles: frozenset[str] = field(default_factory=frozenset)


class ToolPolicy:
    def __init__(self, rules: dict[str, ToolRule]) -> None:
        self.rules = rules

    def decide(self, tool: str, args: Mapping[str, Any], caller: Caller, budget: RunBudget) -> str | None:
        """Return None to allow, or a short reason that is sent back to the model."""
        rule = self.rules.get(tool)
        if rule is None:
            return f"tool '{tool}' is not allowed for this agent"          # default deny
        if rule.roles and not (rule.roles & caller.roles):
            return f"user is not authorized to call '{tool}'"
        if budget.calls >= budget.max_tool_calls:
            return "tool-call budget for this request is exhausted; answer with what you have"
        if rule.risk == "write" and budget.writes >= budget.max_writes:
            return "only one write action is allowed per request"
        if rule.validate and (reason := rule.validate(args)):
            return f"invalid arguments: {reason}"
        return None


def _severity_ok(args: Mapping[str, Any]) -> str | None:
    sev = args.get("severity")
    if not isinstance(sev, int) or not 1 <= sev <= 4:
        return "severity must be an integer from 1 to 4"
    if sev == 1:
        return "severity 1 incidents are declared by the on-call lead, not by the assistant"
    return None


OPS_POLICY = ToolPolicy({
    "search_runbooks":    ToolRule("read"),
    "get_service_health": ToolRule("read"),
    "remember_fact":      ToolRule("read"),      # writes only the caller's own memory partition
    "create_incident":    ToolRule("write", roles=frozenset({"Ops.Responder"}), validate=_severity_ok),
})


def _args(ctx: FunctionInvocationContext) -> dict[str, Any]:
    a = ctx.arguments
    return a.model_dump() if hasattr(a, "model_dump") else dict(a)


def args_digest(args: Mapping[str, Any]) -> str:
    """Audit logs keep a digest, not raw arguments, which may contain personal data."""
    return hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()[:16]


def make_policy_middleware(policy: ToolPolicy):
    @function_middleware
    async def enforce(ctx: FunctionInvocationContext, call_next) -> None:
        caller: Caller = ctx.kwargs.get("caller") or Caller(oid="anonymous")
        budget: RunBudget = ctx.kwargs.get("budget") or RunBudget(max_tool_calls=0)
        name, args = ctx.function.name, _args(ctx)
        rule = policy.rules.get(name)
        with tracer.start_as_current_span(f"execute_tool {name}") as span:
            span.set_attributes({"gen_ai.tool.name": name, "enduser.id": caller.oid,
                                 "tool.risk": rule.risk if rule else "unknown"})
            reason = policy.decide(name, args, caller, budget)
            t0 = time.perf_counter()
            if reason:
                ctx.result = f"REFUSED: {reason}"        # the model sees why and can adapt
                outcome = "refused"
            else:
                budget.calls += 1
                if rule and rule.risk == "write":
                    budget.writes += 1
                try:
                    await call_next()
                    outcome = "ok"
                except Exception as exc:                  # tool failures become observations
                    ctx.result = f"ERROR: {type(exc).__name__}: {exc}"[:500]
                    outcome = "error"
            span.set_attribute("tool.outcome", outcome)
            log.info("tool_call", extra={"audit": {
                "tool": name, "user": caller.oid, "outcome": outcome, "reason": reason,
                "args_sha256": args_digest(args), "ms": round((time.perf_counter() - t0) * 1000)}})
    return enforce
