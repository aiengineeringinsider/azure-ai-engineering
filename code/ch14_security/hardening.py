"""Lab: harden the Project 2 research system without rewriting it.

The red-team findings map to three changes, each a wrapper around Chapter 11 code:
  1. the question passes input validation and Prompt Shields before a run starts;
  2. every retrieved passage is cleaned, screened for indirect attacks, and spotlighted;
  3. researcher findings and the writer's brief pass the output policy before they are
     stored, so an injected link, script, secret, or personal data never reaches a reader.
Security trimming by group (Chapter 9), the citation checks, the verifier, and human review
stay as they were: the new layers add to them, they do not replace them."""
from __future__ import annotations

from types import SimpleNamespace

from ch11_multiagent.research.orchestrator import ResearchOrchestrator
from ch14_security.guardrails.pipeline import Guardrails
from ch14_security.guardrails.spotlight import new_tag, system_note, wrap


class GuardedRetriever:
    """Wraps any retriever with search(query, groups, k) and screens what it returns."""

    def __init__(self, inner, guardrails: Guardrails) -> None:
        self.inner, self.g = inner, guardrails
        self.tag, self.actor, self.resource = new_tag(), "unknown", "unknown"

    def search(self, query: str, groups: list[str], k: int = 4):
        hits = self.inner.search(query, groups=groups, k=k)
        docs = [{"id": str(i), "title": h.title, "text": h.content, "hit": h} for i, h in enumerate(hits)]
        kept = self.g.filter_documents(query, docs, actor=self.actor, resource=self.resource)
        return [SimpleNamespace(title=d["hit"].title, source=d["hit"].source, section=d["hit"].section,
                                content=wrap([d], self.tag)) for d in kept]


class HardenedResearchOrchestrator(ResearchOrchestrator):
    """One instance per worker process; runs are handled one at a time, as in Chapter 11."""

    def __init__(self, agents: dict, retriever, *, guardrails: Guardrails, **kwargs) -> None:
        self.g = guardrails
        self.guarded = GuardedRetriever(retriever, guardrails)
        super().__init__(agents, self.guarded, **kwargs)

    async def run(self, run_id: str):
        state = self.runs.load(run_id)
        if state is not None and state.status == "queued":
            v = self.g.check_input(state.question, actor=state.requested_by, resource=run_id)
            if not v.allowed:
                state.status, state.error = "rejected", f"blocked by {v.layer} guardrail: {v.reason}"
                self.runs.save(state)
                return state
            state.question = v.text                              # the cleaned text is what the agents see
            self.runs.save(state)
        if state is not None:
            self.guarded.tag = new_tag()                         # a fresh boundary per run
            self.guarded.actor, self.guarded.resource = state.requested_by, run_id
        return await super().run(run_id)

    async def _ask(self, role: str, prompt: str, schema, budget, **kwargs) -> dict:
        if role == "researcher":
            prompt = f"{prompt}\n\n{system_note(self.guarded.tag)}"
        out = await super()._ask(role, prompt, schema, budget, **kwargs)
        who = {"actor": self.guarded.actor, "resource": self.guarded.resource}
        if role == "researcher":
            v = self.g.check_output(out["summary"], **who)
            out["summary"] = v.text if v.allowed else "(finding withheld by output policy)"
        elif role == "writer":
            v = self.g.check_output(out["body_markdown"], **who)
            # A withheld brief has no citations, so the deterministic checks fail it and the
            # run ends in human review instead of publishing anything.
            out["body_markdown"] = v.text if v.allowed else ""
            out["summary"] = self.g.check_output(out["summary"], **who).text
        return out
