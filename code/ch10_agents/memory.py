"""Agent memory in four layers.

  conversation  the turns of one session        HistoryProvider (Cosmos DB or Redis)
  working       scratch state for one task      session.state (serialized with the session)
  episodic      what happened in past sessions  Episode records, one per completed turn
  semantic      durable facts about the user    Fact records with embeddings, recalled by similarity

Conversation history comes from Agent Framework's history providers; this module
implements the long-term layers and a context provider that injects them.
"""
from __future__ import annotations

import math
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from agent_framework import ContextProvider, FunctionInvocationContext, tool

Embedder = Callable[[str], list[float]]


@dataclass
class Fact:
    user_id: str
    text: str
    source_session: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    kind: str = "fact"                       # "fact" | "episode"
    embedding: list[float] | None = None


class MemoryStore(Protocol):
    def add(self, fact: Fact) -> None: ...
    def search(self, user_id: str, query_vec: list[float], k: int, kind: str) -> list[Fact]: ...
    def recent(self, user_id: str, k: int, kind: str) -> list[Fact]: ...
    def forget(self, user_id: str) -> int: ...


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class InMemoryStore:
    """For tests and local runs."""

    def __init__(self) -> None:
        self.items: list[Fact] = []

    def add(self, fact: Fact) -> None:
        self.items.append(fact)

    def search(self, user_id, query_vec, k, kind="fact"):
        mine = [f for f in self.items if f.user_id == user_id and f.kind == kind and f.embedding]
        return sorted(mine, key=lambda f: -cosine(f.embedding, query_vec))[:k]

    def recent(self, user_id, k, kind="episode"):
        mine = [f for f in self.items if f.user_id == user_id and f.kind == kind]
        return sorted(mine, key=lambda f: f.created_at, reverse=True)[:k]

    def forget(self, user_id):
        before = len(self.items)
        self.items = [f for f in self.items if f.user_id != user_id]
        return before - len(self.items)


class CosmosMemoryStore:
    """Container `memories`, partition key /user_id, vector index on /embedding.
    Every query is single-partition: a user's memory never mixes with another's."""

    def __init__(self, container) -> None:
        self.c = container

    def add(self, fact: Fact) -> None:
        self.c.upsert_item(asdict(fact))

    def search(self, user_id, query_vec, k, kind="fact"):
        q = ("SELECT TOP @k c.id, c.user_id, c.text, c.source_session, c.created_at, c.kind "
             "FROM c WHERE c.kind = @kind ORDER BY VectorDistance(c.embedding, @v)")
        rows = self.c.query_items(q, parameters=[{"name": "@k", "value": k}, {"name": "@kind", "value": kind},
                                                 {"name": "@v", "value": query_vec}], partition_key=user_id)
        return [Fact(**r) for r in rows]

    def recent(self, user_id, k, kind="episode"):
        q = ("SELECT TOP @k c.id, c.user_id, c.text, c.source_session, c.created_at, c.kind "
             "FROM c WHERE c.kind = @kind ORDER BY c.created_at DESC")
        rows = self.c.query_items(q, parameters=[{"name": "@k", "value": k}, {"name": "@kind", "value": kind}],
                                  partition_key=user_id)
        return [Fact(**r) for r in rows]

    def forget(self, user_id):
        n = 0
        for r in self.c.query_items("SELECT c.id FROM c", partition_key=user_id):
            self.c.delete_item(r["id"], partition_key=user_id)
            n += 1
        return n


# Facts that must never be stored, whatever the model proposes.
_SECRET = re.compile(r"(password|passwd|secret|api[_ -]?key|token|connection string|\b\d{13,19}\b)", re.I)


def make_memory_tools(store: MemoryStore, embed: Embedder):
    """The tool the model uses to write semantic memory (recall is automatic, see
    LongTermMemory). The user id comes from the runtime kwargs (the validated caller),
    never from model arguments: the FunctionInvocationContext parameter is injected
    by the framework and is not part of the schema the model sees."""

    @tool(name="remember_fact")
    def remember_fact(fact: str, ctx: FunctionInvocationContext) -> str:
        """Save a durable fact or preference the user stated about themselves or their work,
        e.g. 'I own the rag-api service'. Do not save secrets or one-off details."""
        caller, session = ctx.kwargs.get("caller"), ctx.kwargs.get("session")
        if caller is None:
            return "REFUSED: no authenticated user"
        fact = fact.strip()
        if not 8 <= len(fact) <= 300:
            return "REFUSED: a fact must be 8-300 characters"
        if _SECRET.search(fact):
            return "REFUSED: facts must not contain credentials or card numbers"
        store.add(Fact(user_id=caller.oid, text=fact, embedding=embed(fact),
                       source_session=getattr(session, "session_id", "") or ""))
        return "saved"

    return [remember_fact]


class LongTermMemory(ContextProvider):
    """Before each run: recall the user's most relevant facts and latest episodes and
    add them to the instructions. After each run: record a one-line episode."""

    def __init__(self, store: MemoryStore, embed: Embedder, *, k_facts: int = 5, k_episodes: int = 3) -> None:
        super().__init__("long_term_memory")
        self.store, self.embed, self.k_facts, self.k_episodes = store, embed, k_facts, k_episodes

    async def before_run(self, *, agent, session, context, state) -> None:
        user = session.state.get("user_oid")
        if not user:
            return
        query = " ".join(m.text for m in context.input_messages if m.text)[-2000:]
        facts = self.store.search(user, self.embed(query), self.k_facts, "fact") if query else []
        episodes = self.store.recent(user, self.k_episodes, "episode")
        if not (facts or episodes):
            return
        lines = ["Known about this user (from memory; may be outdated, verify before acting):"]
        lines += [f"- {f.text}" for f in facts]
        if episodes:
            lines.append("Recent sessions:")
            lines += [f"- {e.created_at[:10]}: {e.text}" for e in episodes]
        context.extend_instructions(self.source_id, "\n".join(lines))

    async def after_run(self, *, agent, session, context, state) -> None:
        user = session.state.get("user_oid")
        if not user or context.response is None:
            return
        asked = " ".join(m.text for m in context.input_messages if m.text)[:160]
        tools = sorted({c.name for m in context.response.messages for c in m.contents
                        if c.type == "function_call" and c.name})
        summary = f"asked: {asked!r}; tools: {', '.join(tools) or 'none'}"
        self.store.add(Fact(user_id=user, text=summary, kind="episode",
                            source_session=session.session_id or ""))


def working_memory(session) -> dict:
    """Task-scoped scratch state; serialized with the session and discarded with it."""
    return session.state.setdefault("working", {"plan": [], "notes": []})
