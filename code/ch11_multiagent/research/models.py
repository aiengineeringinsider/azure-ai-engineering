"""Typed contracts between the research agents. Every hand-off is a schema, not prose:
the orchestrator can validate it, store it, and resume from it."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

# Structured outputs need every field required and no unsupported keywords
# (minLength, maxItems, pattern ...), so limits are enforced in code, not in the schema.


class Step(BaseModel):
    id: str
    question: str
    rationale: str


class Plan(BaseModel):
    objective: str
    steps: list[Step]


class Source(BaseModel):
    id: str            # S1, S2, ... assigned by the orchestrator, not the model
    title: str
    url: str
    quote: str


class Finding(BaseModel):
    step_id: str
    summary: str
    source_ids: list[str]
    confidence: Literal["low", "medium", "high"]


class Report(BaseModel):
    title: str
    summary: str
    body_markdown: str
    cited_source_ids: list[str]


class Issue(BaseModel):
    claim: str
    problem: str
    severity: Literal["minor", "major"]


class Verdict(BaseModel):
    passed: bool
    issues: list[Issue]


Status = Literal["queued", "planning", "researching", "writing", "verifying",
                 "needs_review", "completed", "rejected", "failed"]
TERMINAL = {"completed", "rejected", "failed"}


class RunState(BaseModel):
    run_id: str
    question: str
    requested_by: str
    groups: list[str] = []
    status: Status = "queued"
    plan: Plan | None = None
    sources: list[Source] = []
    findings: list[Finding] = []
    report: Report | None = None
    verdict: Verdict | None = None
    revisions: int = 0
    tokens: int = 0
    usd: float = 0.0
    error: str | None = None
    review_note: str | None = None
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
