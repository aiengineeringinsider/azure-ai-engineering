"""Project 2: planner -> researchers (parallel) -> writer -> verifier, with checkpoints.

The orchestrator is ordinary code. Agents decide content; code decides control flow,
limits, persistence, and when a person must look. A redelivered queue message resumes
the run from its last completed step.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from typing import Protocol

from agent_framework import FunctionInvocationContext, tool
from opentelemetry import trace

from ch11_multiagent.reliability import Budget, BudgetExceeded, LoopGuard, StepStore, call_with_retry, once, step_key
from ch11_multiagent.research.models import TERMINAL, Finding, Issue, Plan, Report, RunState, Source, Verdict

tracer = trace.get_tracer("project2.research")
MAX_STEPS, MAX_PARALLEL, MAX_REVISIONS = 5, 3, 2
CITE = re.compile(r"\[(S\d+)\]")


class RunRepo(Protocol):
    def load(self, run_id: str) -> RunState | None: ...
    def save(self, state: RunState) -> None: ...


class MemoryRunRepo:
    def __init__(self) -> None:
        self.runs: dict[str, dict] = {}

    def load(self, run_id):
        return RunState.model_validate(self.runs[run_id]) if run_id in self.runs else None

    def save(self, state):
        self.runs[state.run_id] = state.model_dump()


def make_search_tool(retriever, groups: list[str], collected: dict[str, dict], prefix: str):
    """Search tool bound to the requesting user's groups (security trimming from
    Chapter 9) and to a collector that records what was actually returned."""

    @tool(name="search_internal")
    def search_internal(query: str, ctx: FunctionInvocationContext) -> str:
        """Search internal documents. Returns passages with ids you can cite."""
        guard: LoopGuard | None = ctx.kwargs.get("guard")
        if guard:
            guard.observe("researcher", "search", query.lower().strip())
        out = []
        for p in retriever.search(query, groups=groups, k=4):
            pid = f"{prefix}P{len(collected) + 1}"
            collected[pid] = {"title": p.title, "url": p.source, "quote": p.content[:600]}
            out.append({"id": pid, "title": p.title, "section": p.section, "text": p.content[:1200]})
        return json.dumps(out) if out else "no results"

    return search_internal


def citations_valid(report: Report, sources: list[Source]) -> list[str]:
    """Deterministic checks the verifier model cannot overrule."""
    known = {s.id for s in sources}
    cited = set(CITE.findall(report.body_markdown))
    problems = [f"unknown source id {c}" for c in sorted(cited - known)]
    if not cited:
        problems.append("the brief cites no sources")
    paragraphs = [p for p in report.body_markdown.split("\n\n") if p.strip() and not p.lstrip().startswith("#")]
    problems += [f"uncited paragraph: {p[:60]!r}" for p in paragraphs if not CITE.search(p)]
    return problems


class ResearchOrchestrator:
    def __init__(self, agents: dict, retriever, *, steps: StepStore, runs: RunRepo,
                 budget_factory: Callable[[], Budget] = Budget) -> None:
        self.a, self.retriever, self.steps, self.runs, self.budget_factory = agents, retriever, steps, runs, budget_factory

    async def _ask(self, role: str, prompt: str, schema, budget: Budget, **kwargs) -> dict:
        budget.check(role)
        with tracer.start_as_current_span(f"invoke_agent {role}") as span:
            res = await call_with_retry(
                lambda: self.a[role].run(prompt, options={"response_format": schema}, **kwargs), budget=budget)
            budget.charge(res.usage_details)
            span.set_attributes({"gen_ai.agent.name": role, "run.tokens": budget.tokens})
            if res.value is None:
                raise ValueError(f"{role} returned no structured output")
            return res.value.model_dump()

    def _set(self, state: RunState, budget: Budget, **changes) -> None:
        for k, v in changes.items():
            setattr(state, k, v)
        state.tokens, state.usd = budget.tokens, round(budget.usd, 4)
        self.runs.save(state)

    async def run(self, run_id: str) -> RunState:
        state = self.runs.load(run_id)
        if state is None:
            raise KeyError(run_id)
        if state.status in TERMINAL or state.status == "needs_review":
            return state                                   # duplicate delivery: nothing to do
        budget = self.budget_factory()
        with tracer.start_as_current_span("research.run") as span:
            span.set_attributes({"run.id": run_id, "enduser.id": state.requested_by})
            try:
                await self._execute(state, budget)
            except BudgetExceeded as exc:
                self._set(state, budget, status="needs_review", error=f"stopped: {exc}")
            except Exception as exc:                       # non-transient: record, then re-raise for DLQ
                self._set(state, budget, status="failed", error=f"{type(exc).__name__}: {exc}"[:500])
                raise
            span.set_attribute("run.status", state.status)
        return state

    async def _execute(self, state: RunState, budget: Budget) -> None:
        rid = state.run_id
        # 1. plan
        self._set(state, budget, status="planning")
        plan = Plan.model_validate(await once(self.steps, step_key(rid, "plan", state.question), lambda: self._ask(
            "planner", f"Question: {state.question}", Plan, budget)))
        plan.steps = plan.steps[:MAX_STEPS]
        self._set(state, budget, plan=plan, status="researching")

        # 2. research steps in parallel, each checkpointed
        sem = asyncio.Semaphore(MAX_PARALLEL)

        async def research(step):
            async def do():
                collected: dict[str, dict] = {}
                search = make_search_tool(self.retriever, state.groups, collected, prefix=f"{step.id}-")
                f = await self._ask("researcher", f"Sub-question {step.id}: {step.question}", Finding, budget,
                                    tools=[search], function_invocation_kwargs={"guard": LoopGuard(max_turns=6)})
                f["step_id"] = step.id
                return {"finding": f, "passages": {k: v for k, v in collected.items() if k in f["source_ids"]}}
            async with sem:
                return await once(self.steps, step_key(rid, f"research:{step.id}", step.question), do)

        results = await asyncio.gather(*(research(s) for s in plan.steps))
        sources, findings, alias = [], [], {}
        for r in results:
            for pid, p in r["passages"].items():
                alias[pid] = f"S{len(sources) + 1}"
                sources.append(Source(id=alias[pid], **p))
            f = Finding.model_validate(r["finding"])
            f.source_ids = [alias[i] for i in f.source_ids if i in alias]
            findings.append(f)
        self._set(state, budget, sources=sources, findings=findings, status="writing")

        # 3. write and verify, with bounded revisions
        feedback = ""
        for revision in range(MAX_REVISIONS + 1):
            material = json.dumps({"question": state.question, "findings": [f.model_dump() for f in findings],
                                   "sources": [s.model_dump() for s in sources], "reviewer_feedback": feedback})
            report = Report.model_validate(await once(self.steps, step_key(rid, f"write:{revision}", material),
                                                      lambda: self._ask("writer", material, Report, budget)))
            self._set(state, budget, report=report, status="verifying", revisions=revision)
            problems = citations_valid(report, sources)
            check = json.dumps({"brief": report.body_markdown, "sources": [s.model_dump() for s in sources]})
            verdict = Verdict.model_validate(await once(self.steps, step_key(rid, f"verify:{revision}", check),
                                                        lambda: self._ask("verifier", check, Verdict, budget)))
            verdict.issues += [Issue(claim="-", problem=p, severity="major") for p in problems]
            verdict.passed = verdict.passed and not problems
            self._set(state, budget, verdict=verdict)
            if verdict.passed:
                self._set(state, budget, status="completed")
                return
            feedback = "\n".join(f"- {i.problem} ({i.claim})" for i in verdict.issues)
        # 4. still failing: a person decides
        self._set(state, budget, status="needs_review", error="verification failed after revisions")
