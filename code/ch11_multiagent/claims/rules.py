"""Deterministic business rules: the only component allowed to compute a payout or an
outcome. Versioned, unit tested, and explainable line by line to a regulator."""
from __future__ import annotations

from datetime import date

from ch11_multiagent.claims.models import ClaimFields, Decision, Policy, RiskScore

RULES_VERSION = "claims-rules-2026.12.1"
AUTO_APPROVE_MAX = 2_500.0       # currency units
AUTO_APPROVE_MAX_RISK = 0.20
SIU_MIN_RISK = 0.70


def decide(fields: ClaimFields, policy: Policy | None, score: RiskScore | None,
           extraction_issues: list[str]) -> Decision:
    reasons: list[str] = []

    def refer(outcome="refer_adjuster", payout=0.0):
        return Decision(outcome=outcome, payout=round(max(payout, 0.0), 2), reasons=reasons,
                        rules_version=RULES_VERSION)

    if policy is None:
        reasons.append("R01 policy not found")
        return refer()
    try:
        loss = date.fromisoformat(fields.loss_date)
    except ValueError:
        reasons.append("R02 loss date missing or invalid")
        return refer()
    if not (date.fromisoformat(policy.active_from) <= loss <= date.fromisoformat(policy.active_to)):
        reasons.append("R03 loss date outside policy period")
        return refer("recommend_deny")                    # a person confirms every denial
    if fields.loss_type not in policy.covered:
        reasons.append(f"R04 loss type {fields.loss_type} not covered")
        return refer("recommend_deny")

    payout = min(fields.claimed_amount, policy.limit) - policy.deductible
    if fields.claimed_amount > policy.limit:
        reasons.append("R05 claimed amount above limit; capped")
    if payout <= 0:
        reasons.append("R06 amount does not exceed deductible")
        return refer("recommend_deny")

    if score is None:
        reasons.append("R10 risk score unavailable")
        return refer(payout=payout)                       # degrade to a person, never to auto-approve
    if score.probability >= SIU_MIN_RISK:
        reasons.append(f"R11 risk {score.probability:.2f} >= {SIU_MIN_RISK}: special investigation")
        return refer("refer_siu", payout)
    if extraction_issues:
        reasons.extend(f"R20 extraction: {i}" for i in extraction_issues)
        return refer(payout=payout)
    if fields.claimed_amount <= AUTO_APPROVE_MAX and score.probability < AUTO_APPROVE_MAX_RISK:
        reasons.append("R30 low amount and low risk")
        return Decision(outcome="auto_approve", payout=round(payout, 2), reasons=reasons,
                        rules_version=RULES_VERSION)
    reasons.append("R31 above auto-approval thresholds")
    return refer(payout=payout)
