"""Project 3 data contracts. The LLM fills ClaimFields; everything after that is typed
data flowing through deterministic code, a statistical model, and people."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


class ClaimFields(BaseModel):
    """What the extraction model must return (structured output: all fields required)."""
    policy_number: str
    claimant_name: str
    loss_date: str                     # ISO 8601 date, "" if not found
    loss_type: Literal["auto_collision", "auto_glass", "auto_theft", "property_water", "property_fire", "other"]
    claimed_amount: float              # in policy currency, 0 if not found
    description: str
    police_report_number: str          # "" if none
    evidence_quotes: list[str]         # exact phrases from the document supporting the fields


class RiskScore(BaseModel):
    probability: float                 # estimated probability that the claim needs investigation
    model_version: str
    top_factors: list[str]


class Decision(BaseModel):
    outcome: Literal["auto_approve", "refer_adjuster", "refer_siu", "recommend_deny"]
    payout: float
    reasons: list[str]                 # human-readable, stable reason codes first
    rules_version: str


class Policy(BaseModel):
    number: str
    active_from: str
    active_to: str
    covered: list[str]
    limit: float
    deductible: float


Stage = Literal["received", "extracted", "scored", "decided", "awaiting_approval",
                "approved", "rejected", "paid", "failed"]


class ClaimState(BaseModel):
    claim_id: str
    document_url: str
    stage: Stage = "received"
    fields: ClaimFields | None = None
    extraction_issues: list[str] = []
    score: RiskScore | None = None
    decision: Decision | None = None
    summary_for_adjuster: str = ""
    approver: str | None = None
    payment_id: str | None = None
    history: list[dict] = []
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def log(self, event: str, **data) -> None:
        """Append-only audit trail kept with the claim (and mirrored to Log Analytics)."""
        self.history.append({"at": datetime.now(timezone.utc).isoformat(), "event": event, **data})
