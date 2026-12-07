"""Project 3 stage handlers. Each Service Bus queue drives one stage:

  claims-intake   blob event        -> received         (one claim per blob version)
  claims-extract  received          -> extracted        (Document Intelligence + LLM)
  claims-score    extracted         -> scored           (Azure ML endpoint)
  claims-decide   scored            -> decided -> awaiting_approval | approved  (rules)
  (HTTP)          awaiting_approval -> approved | rejected                       (a person)
  claims-pay      approved          -> paid             (payment system, idempotent)

Every handler is idempotent: it acts only if the claim is in the stage it expects,
so a redelivered message is a no-op. State is saved before the next message is sent;
if the send fails, the redelivered message finds the stage already advanced and
re-sends (at-least-once, with idempotent consumers).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ch11_multiagent.claims.extraction import validate_fields
from ch11_multiagent.claims.models import ClaimFields, ClaimState, Policy, RiskScore
from ch11_multiagent.claims.rules import decide
from ch11_multiagent.claims.scoring import features

log = logging.getLogger("claims")
SENIOR_APPROVAL_ABOVE = 10_000.0


class ClaimRepo(Protocol):
    def load(self, claim_id: str) -> ClaimState | None: ...
    def save(self, state: ClaimState) -> None: ...


class Bus(Protocol):
    def send(self, queue: str, claim_id: str) -> None: ...


@dataclass
class Deps:
    repo: ClaimRepo
    bus: Bus
    read_document: Callable[[str], str]                 # url -> Markdown
    extract: Callable[[str], ClaimFields]               # Markdown -> fields (LLM)
    policies: Callable[[str], Policy | None]            # policy administration system
    score: Callable[[dict], RiskScore]                  # Azure ML endpoint
    summarize: Callable[[ClaimState], str]              # LLM, explanation only
    pay: Callable[[str, float], str]                    # payment system: (idempotency key, amount) -> id
    require_human_for_all: bool = False


class StageConflict(Exception):
    """The claim is not in the expected stage: a duplicate or out-of-order message."""


def _load(deps: Deps, claim_id: str, expected: str) -> ClaimState | None:
    s = deps.repo.load(claim_id)
    if s is None:
        raise KeyError(claim_id)
    if s.stage != expected:
        log.info("skip %s: stage %s, expected %s", claim_id, s.stage, expected)
        return None
    return s


def on_intake(deps: Deps, blob_url: str, etag: str) -> str:
    """Blob created -> a claim record. The ID is derived from the blob version, so an
    Event Grid retry or a duplicate event never creates a second claim."""
    import hashlib
    claim_id = "CLM-" + hashlib.sha256(f"{blob_url}|{etag}".encode()).hexdigest()[:12].upper()
    if deps.repo.load(claim_id) is None:
        state = ClaimState(claim_id=claim_id, document_url=blob_url)
        state.log("received", url=blob_url)
        deps.repo.save(state)
    deps.bus.send("claims-extract", claim_id)           # duplicate detection drops repeats
    return claim_id


def on_extract(deps: Deps, claim_id: str) -> str:
    s = _load(deps, claim_id, "received")
    if s is None:
        return "skipped"
    md = deps.read_document(s.document_url)
    s.fields = deps.extract(md)
    s.extraction_issues = validate_fields(s.fields, md)
    s.stage = "extracted"
    s.log("extracted", issues=s.extraction_issues)
    deps.repo.save(s)
    deps.bus.send("claims-score", claim_id)
    return s.stage


def on_score(deps: Deps, claim_id: str, *, last_attempt: bool = False) -> str:
    s = _load(deps, claim_id, "extracted")
    if s is None:
        return "skipped"
    policy = deps.policies(s.fields.policy_number)
    try:
        s.score = deps.score(features(s.fields, policy)) if policy else None
    except Exception as exc:
        if not last_attempt:
            raise                                       # let Service Bus retry a transient failure
        s.log("score_unavailable", error=type(exc).__name__)   # rules will route to a person
    s.stage = "scored"
    s.log("scored", probability=s.score.probability if s.score else None,
          model=s.score.model_version if s.score else None)
    deps.repo.save(s)
    deps.bus.send("claims-decide", claim_id)
    return s.stage


def on_decide(deps: Deps, claim_id: str) -> str:
    s = _load(deps, claim_id, "scored")
    if s is None:
        return "skipped"
    s.decision = decide(s.fields, deps.policies(s.fields.policy_number), s.score, s.extraction_issues)
    s.log("decided", outcome=s.decision.outcome, reasons=s.decision.reasons, rules=s.decision.rules_version)
    s.summary_for_adjuster = deps.summarize(s)
    if s.decision.outcome == "auto_approve" and not deps.require_human_for_all:
        s.stage, s.approver = "approved", "rules:auto"
        deps.repo.save(s)
        deps.bus.send("claims-pay", claim_id)
    else:
        s.stage = "awaiting_approval"
        deps.repo.save(s)
        deps.bus.send("claims-review", claim_id)        # a Logic App posts a Teams approval card
    return s.stage


def on_review(deps: Deps, claim_id: str, *, approver: str, roles: set[str], approve: bool,
              note: str, payout: float | None = None) -> ClaimState:
    s = _load(deps, claim_id, "awaiting_approval")
    if s is None:
        raise StageConflict(claim_id)
    amount = payout if payout is not None else s.decision.payout
    needed = "Claims.SeniorApprover" if amount > SENIOR_APPROVAL_ABOVE else "Claims.Approver"
    if needed not in roles and "Claims.SeniorApprover" not in roles:
        raise PermissionError(f"{needed} role required for {amount:,.2f}")
    if approve and amount <= 0:
        raise ValueError("an approved claim needs a positive payout")
    s.approver = approver
    s.log("reviewed", approver=approver, approve=approve, payout=amount, note=note,
          overrides_rules=(approve and s.decision.outcome == "recommend_deny") or amount != s.decision.payout)
    if approve:
        s.decision.payout = round(amount, 2)
        s.stage = "approved"
        deps.repo.save(s)
        deps.bus.send("claims-pay", claim_id)
    else:
        s.stage = "rejected"
        deps.repo.save(s)
    return s


def on_pay(deps: Deps, claim_id: str) -> str:
    s = _load(deps, claim_id, "approved")
    if s is None:
        return "skipped"
    # The claim ID is the idempotency key: a retried call returns the same payment.
    s.payment_id = deps.pay(claim_id, s.decision.payout)
    s.stage = "paid"
    s.log("paid", payment_id=s.payment_id, amount=s.decision.payout)
    deps.repo.save(s)
    return s.stage


class MemoryClaimRepo:
    def __init__(self) -> None:
        self.items: dict[str, dict] = {}

    def load(self, claim_id):
        return ClaimState.model_validate(self.items[claim_id]) if claim_id in self.items else None

    def save(self, state):
        self.items[state.claim_id] = state.model_dump()
