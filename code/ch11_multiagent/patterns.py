"""Orchestration patterns with Microsoft Agent Framework.

  sequential          A -> B -> C, each sees the previous output        SequentialBuilder
  parallel            fan out to N agents, aggregate                     ConcurrentBuilder
  router              classify once, send to one specialist              Router (below)
  supervisor          a manager picks who speaks next, bounded rounds    GroupChatBuilder
  hierarchical        a supervisor whose participants are supervisors    nest workflows as agents
  planner-executor    plan once, execute steps, verify                   research/orchestrator.py
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Literal

from agent_framework import Agent
from agent_framework.orchestrations import ConcurrentBuilder, GroupChatBuilder, SequentialBuilder
from pydantic import BaseModel, Field


def sequential(*agents: Agent):
    """Writer -> reviewer -> editor. Simple and debuggable; latency adds up."""
    return SequentialBuilder(participants=list(agents)).build()


def parallel(agents: Sequence[Agent], combine: Callable[[dict[str, str]], str] | None = None):
    """Independent perspectives at once (security, cost, and reliability reviewers).
    Latency is the slowest agent; cost is the sum."""
    async def aggregate(results) -> str:
        by_agent = {r.executor_id: r.agent_response.messages[-1].text for r in results}
        return combine(by_agent) if combine else "\n\n".join(f"## {k}\n{v}" for k, v in by_agent.items())
    return ConcurrentBuilder(participants=list(agents)).with_aggregator(aggregate).build()


def supervisor(participants: Sequence[Agent], manager: Agent, *, max_rounds: int = 8,
               done: Callable[[list], bool] | None = None):
    """A manager agent chooses the next speaker. Always bound the rounds and give a
    termination condition; unbounded group chats are the classic multi-agent cost leak."""
    return GroupChatBuilder(participants=list(participants), orchestrator_agent=manager,
                            max_rounds=max_rounds, termination_condition=done).build()


class Route(BaseModel):
    target: Literal["billing", "technical", "claims", "human"]
    confidence: float = Field(ge=0, le=1)
    reason: str


class Router:
    """Deterministic rules first (cheap, auditable), a classifier agent second, and a
    human queue when the classifier is unsure. Every decision returns its reason."""

    RULES: list[tuple[str, str]] = [("invoice", "billing"), ("refund", "billing"),
                                    ("claim number", "claims"), ("error code", "technical")]

    def __init__(self, classifier: Agent | None, specialists: dict[str, Agent], *, min_confidence: float = 0.7):
        self.classifier, self.specialists, self.min_confidence = classifier, specialists, min_confidence

    async def route(self, text: str) -> Route:
        lowered = text.lower()
        for needle, target in self.RULES:
            if needle in lowered:
                return Route(target=target, confidence=1.0, reason=f"rule: contains '{needle}'")
        if self.classifier is None:
            return Route(target="human", confidence=0.0, reason="no rule matched and no classifier")
        result = await self.classifier.run(text, options={"response_format": Route})
        r: Route = result.value
        if r.confidence < self.min_confidence or r.target not in self.specialists:
            return Route(target="human", confidence=r.confidence, reason=f"low confidence: {r.reason}")
        return r

    async def handle(self, text: str) -> tuple[Route, str]:
        r = await self.route(text)
        if r.target == "human":
            return r, "Routed to a person."
        return r, (await self.specialists[r.target].run(text)).text
