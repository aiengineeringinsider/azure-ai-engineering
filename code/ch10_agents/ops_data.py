"""Seed data and a tiny incident store for the Chapter 10 lab.

The lab's domain is an internal platform team: engineers ask the assistant about
service health, look up runbooks, and open incidents. In production the store is an
ITSM system (ServiceNow, Jira Service Management, Azure DevOps); the MCP server is
the only component that talks to it, so swapping the backend changes no agent code.
"""
from __future__ import annotations

import itertools
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

RUNBOOKS = [
    {"id": "RB-101", "service": "search", "title": "AI Search throttling (503/429)",
     "steps": "Check replica count and query rate; scale replicas; enable client retry with backoff."},
    {"id": "RB-102", "service": "openai", "title": "Azure OpenAI 429 rate limiting",
     "steps": "Read retry-after-ms; check TPM quota per deployment; move burst traffic to a second region."},
    {"id": "RB-103", "service": "cosmos", "title": "Cosmos DB 429 request rate too large",
     "steps": "Inspect RU consumption by partition; fix hot partition key; raise autoscale max RU/s."},
    {"id": "RB-104", "service": "rag-api", "title": "RAG API p95 latency regression",
     "steps": "Compare traces by rag.retrieve and rag.generate spans; roll back the last revision if retrieval regressed."},
]

SERVICES = {
    "search": {"status": "degraded", "detail": "p95 query latency 2.4 s (SLO 1.0 s) since 09:10 UTC"},
    "openai": {"status": "healthy", "detail": "429 rate 0.2%"},
    "cosmos": {"status": "healthy", "detail": "normalized RU 41%"},
    "rag-api": {"status": "healthy", "detail": "p95 3.1 s, error rate 0.1%"},
}


@dataclass
class Incident:
    id: str
    title: str
    service: str
    severity: int
    created_by: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = "open"


class IncidentStore:
    """Thread-safe in-memory store with an idempotency key, so a retried tool call
    never opens a second incident."""

    def __init__(self) -> None:
        self._items: dict[str, Incident] = {}
        self._by_key: dict[str, str] = {}
        self._seq = itertools.count(1001)
        self._lock = threading.Lock()

    def create(self, *, title: str, service: str, severity: int, created_by: str,
               idempotency_key: str | None = None) -> Incident:
        with self._lock:
            if idempotency_key and idempotency_key in self._by_key:
                return self._items[self._by_key[idempotency_key]]
            inc = Incident(id=f"INC-{next(self._seq)}", title=title, service=service,
                           severity=severity, created_by=created_by)
            self._items[inc.id] = inc
            if idempotency_key:
                self._by_key[idempotency_key] = inc.id
            return inc

    def list_open(self, service: str | None = None) -> list[dict]:
        return [asdict(i) for i in self._items.values()
                if i.status == "open" and (service is None or i.service == service)]
