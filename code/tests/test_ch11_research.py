"""Chapter 11 tests, part 1: reliability primitives, orchestration patterns, and
Project 2 (planner, researchers, writer, verifier) with scripted models."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from agent_framework import (Agent, BaseChatClient, ChatMiddlewareLayer, ChatResponse, Content,
                             FunctionInvocationLayer, Message)
from fastapi.testclient import TestClient

from ch11_multiagent import patterns
from ch11_multiagent.reliability import (Budget, BudgetExceeded, LoopGuard, MemoryStepStore, TransientError,
                                         call_with_retry, once, step_key)
from ch11_multiagent.research import api, worker
from ch11_multiagent.research.models import Report, RunState, Source
from ch11_multiagent.research.orchestrator import MemoryRunRepo, ResearchOrchestrator, citations_valid

run = asyncio.run


class Scripted(FunctionInvocationLayer, ChatMiddlewareLayer, BaseChatClient):
    """Steps: ("tool", name, args) for a tool call, a dict for JSON output, a str for text."""

    def __init__(self, script, usage=(100, 50)):
        super().__init__()
        self.script, self.calls, self.usage = list(script), 0, usage

    async def _inner_get_response(self, *, messages, stream, options, **kwargs):
        self.calls += 1
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        usage = {"input_token_count": self.usage[0], "output_token_count": self.usage[1]}
        if isinstance(step, tuple):
            c = Content.from_function_call(call_id=f"c{self.calls}", name=step[1], arguments=step[2])
            return ChatResponse(messages=[Message(role="assistant", contents=[c])], usage_details=usage)
        text = json.dumps(step) if isinstance(step, dict) else step
        return ChatResponse(messages=[Message(role="assistant", contents=[text])], usage_details=usage)


# ------------------------------------------------------------------ reliability
def test_budget_charges_and_stops():
    b = Budget(max_tokens=1000, max_steps=3, usd_per_1k_in=1.0, usd_per_1k_out=2.0)
    b.charge({"input_token_count": 400, "output_token_count": 100})
    assert b.tokens == 500 and b.usd == pytest.approx(0.6)
    b.charge({"input_token_count": 400, "output_token_count": 200})
    with pytest.raises(BudgetExceeded, match="token"):
        b.check()


def test_retry_only_transient_and_respects_attempts():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise TransientError("429")
        return "ok"

    async def nosleep(_):
        return None
    assert run(call_with_retry(flaky, sleep=nosleep)) == "ok" and calls["n"] == 3

    async def broken():
        calls["n"] += 1
        raise ValueError("bad request")
    calls["n"] = 0
    with pytest.raises(ValueError):
        run(call_with_retry(broken, sleep=nosleep))
    assert calls["n"] == 1


def test_once_checkpoints_and_loopguard():
    store, n = MemoryStepStore(), {"c": 0}

    async def work():
        n["c"] += 1
        return {"v": n["c"]}
    k = step_key("r1", "plan", {"q": "x"})
    assert run(once(store, k, work)) == run(once(store, k, work)) == {"v": 1}
    g = LoopGuard(max_repeats=2)
    g.observe("a", "search", "q")
    g.observe("a", "search", "q")
    with pytest.raises(BudgetExceeded, match="repeated"):
        g.observe("a", "search", "q")


# ------------------------------------------------------------------ patterns
def echo(tag):
    class Echo(FunctionInvocationLayer, ChatMiddlewareLayer, BaseChatClient):
        async def _inner_get_response(self, *, messages, stream, options, **kwargs):
            return ChatResponse(messages=[Message(role="assistant", contents=[f"{tag}({messages[-1].text[:20]})"])])
    return Agent(Echo(), tag, name=tag)


def test_sequential_and_parallel_patterns():
    seq = run(patterns.sequential(echo("A"), echo("B")).run("task")).get_outputs()[0]
    assert seq.text == "B(A(task))"
    par = run(patterns.parallel([echo("sec"), echo("cost")]).run("plan")).get_outputs()[0]
    assert "## sec\nsec(plan)" in par and "## cost\ncost(plan)" in par


def test_router_rules_classifier_and_low_confidence():
    specialists = {"billing": echo("billing"), "technical": echo("tech")}
    r = patterns.Router(None, specialists)
    assert run(r.route("Where is my invoice?")).target == "billing"
    sure = Agent(Scripted([{"target": "technical", "confidence": 0.9, "reason": "API error"}]), "classify")
    route, answer = run(patterns.Router(sure, specialists).handle("The API returns 500"))
    assert route.target == "technical" and answer.startswith("tech(")
    unsure = Agent(Scripted([{"target": "technical", "confidence": 0.4, "reason": "unclear"}]), "classify")
    assert run(patterns.Router(unsure, specialists).route("hello")).target == "human"


# ------------------------------------------------------------------ Project 2
class FakeRetriever:
    def __init__(self):
        self.calls = []

    def search(self, query, groups, k=4):
        self.calls.append((query, tuple(groups)))
        return [SimpleNamespace(title="Leave policy", source="https://st/policy.pdf", section="Parental",
                                content="Employees receive 16 weeks of paid parental leave.")]


PLAN = {"objective": "o", "steps": [{"id": "s1", "question": "How long is parental leave?", "rationale": "r"},
                                    {"id": "s2", "question": "Is it paid?", "rationale": "r"}]}


def finding(step):
    return {"step_id": step, "summary": "16 weeks paid", "source_ids": [f"{step}-P1"], "confidence": "high"}


GOOD = {"title": "Leave", "summary": "s", "body_markdown": "Parental leave is 16 weeks [S1].\n\nIt is paid [S2].",
        "cited_source_ids": ["S1", "S2"]}
BAD = {**GOOD, "body_markdown": "Parental leave is 20 weeks [S9].\n\nIt is unpaid."}


class FakeResearcher(FunctionInvocationLayer, ChatMiddlewareLayer, BaseChatClient):
    """Searches once, then reports a finding for the sub-question it was given."""

    async def _inner_get_response(self, *, messages, stream, options, **kwargs):
        step = messages[0].text.split()[1].rstrip(":")              # "Sub-question s1: ..."
        usage = {"input_token_count": 80, "output_token_count": 40}
        if any(c.type == "function_result" for m in messages for c in m.contents):
            return ChatResponse(messages=[Message(role="assistant", contents=[json.dumps(finding(step))])],
                                usage_details=usage)
        call = Content.from_function_call(call_id=f"c-{step}", name="search_internal", arguments={"query": step})
        return ChatResponse(messages=[Message(role="assistant", contents=[call])], usage_details=usage)


def agents(writer_script, verifier_script):
    researcher = FakeResearcher()
    return {"planner": Agent(Scripted([PLAN]), "p"), "researcher": Agent(researcher, "r"),
            "writer": Agent(Scripted(writer_script), "w"), "verifier": Agent(Scripted(verifier_script), "v")}


def new_run(repo, rid="run-1"):
    repo.save(RunState(run_id=rid, question="What is our parental leave policy?", requested_by="u1", groups=["hr"]))


def orchestrator(writer, verifier, budget=Budget):
    repo, steps, retr = MemoryRunRepo(), MemoryStepStore(), FakeRetriever()
    new_run(repo)
    orch = ResearchOrchestrator(agents(writer, verifier), retr, steps=steps, runs=repo, budget_factory=budget)
    return orch, repo, steps, retr


def test_research_happy_path_with_revision_and_checkpoints():
    orch, repo, steps, retr = orchestrator(
        [BAD, GOOD], [{"passed": True, "issues": []}])
    state = run(orch.run("run-1"))
    assert state.status == "completed" and state.revisions == 1
    assert [s.id for s in state.sources] == ["S1", "S2"] and state.findings[1].source_ids == ["S2"]
    assert all(g == ("hr",) for _, g in retr.calls)                 # security trimming by user groups
    assert state.tokens > 0 and len(steps.data) == 7                # plan, 2 research, 2 writes, 2 verifies
    assert run(orch.run("run-1")).status == "completed"             # redelivery is a no-op


def test_research_needs_review_after_failed_verification_and_budget():
    orch, repo, *_ = orchestrator([BAD], [{"passed": False, "issues": [
        {"claim": "20 weeks", "problem": "contradicted by S1", "severity": "major"}]}])
    state = run(orch.run("run-1"))
    assert state.status == "needs_review" and state.revisions == 2
    assert any("unknown source id S9" in i.problem for i in state.verdict.issues)
    tight, repo2, *_ = orchestrator([GOOD], [{"passed": True, "issues": []}], budget=lambda: Budget(max_steps=2))
    assert run(tight.run("run-1")).status == "needs_review"


def test_citation_checks():
    srcs = [Source(id="S1", title="t", url="u", quote="q")]
    assert citations_valid(Report(**{**GOOD, "body_markdown": "A [S1]."}), srcs) == []
    problems = citations_valid(Report(**BAD), srcs)
    assert "unknown source id S9" in problems and any(p.startswith("uncited paragraph") for p in problems)


# ------------------------------------------------------------------ API and worker
def principal(oid, roles=()):
    import base64
    claims = [{"typ": "oid", "val": oid}] + [{"typ": "roles", "val": r} for r in roles]
    return {"x-ms-client-principal": base64.b64encode(json.dumps({"claims": claims}).encode()).decode()}


def test_api_submit_status_and_four_eyes_review():
    repo, sent = MemoryRunRepo(), []
    api.app.dependency_overrides[api.get_backend] = lambda: (repo, sent.append)
    c = TestClient(api.app)
    rid = c.post("/research", json={"question": "What is the leave policy?"}, headers=principal("u1")).json()["run_id"]
    assert sent == [rid] and c.get(f"/research/{rid}", headers=principal("u2")).status_code == 404
    st = repo.load(rid)
    st.status = "needs_review"
    repo.save(st)
    assert c.post(f"/research/{rid}/review", json={"approve": True, "note": "looks fine"},
                  headers=principal("u1", ["Research.Reviewer"])).status_code == 403
    r = c.post(f"/research/{rid}/review", json={"approve": False, "note": "wrong figure"},
               headers=principal("lead", ["Research.Reviewer"]))
    assert r.json()["status"] == "rejected"


class FakeReceiver:
    def __init__(self):
        self.done = []

    def complete_message(self, m):
        self.done.append(("complete", str(m)))

    def abandon_message(self, m):
        self.done.append(("abandon", str(m)))

    def dead_letter_message(self, m, reason, error_description):
        self.done.append(("dlq", reason))


def test_worker_settles_messages_correctly():
    class Orch:
        def __init__(self, exc=None):
            self.exc = exc

        async def run(self, run_id):
            if self.exc:
                raise self.exc
            return SimpleNamespace(status="completed")
    for orch, expected in [(Orch(), "complete"), (Orch(TransientError("503")), "abandon"),
                           (Orch(ValueError("bad")), "dlq"), (Orch(KeyError("x")), "dlq")]:
        rec = FakeReceiver()
        run(worker.handle(orch, rec, "run-9"))
        assert rec.done[0][0] == expected
