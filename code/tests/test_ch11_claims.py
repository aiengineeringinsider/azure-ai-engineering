"""Chapter 11 tests, part 2: Project 3 claims automation (rules, validation, stage
handlers with idempotency and approvals, the risk model's scoring contract)."""
import json
from datetime import date

import pytest

from ch11_multiagent.claims import workflow as wf
from ch11_multiagent.claims.extraction import validate_fields
from ch11_multiagent.claims.models import ClaimFields, ClaimState, Policy, RiskScore
from ch11_multiagent.claims.rules import decide
from ch11_multiagent.claims.scoring import FEATURES, features

POLICY = Policy(number="AU-123456", active_from="2026-01-01", active_to="2026-12-31",
                covered=["auto_collision", "auto_glass"], limit=20_000, deductible=500)
DOC = ("First notice of loss. Policy AU-123456. Claimant: Ana Silva. On 2026-03-14 my car was hit "
       "while parked. Repair estimate: 1,800.00. Police report 77-1234.")


def fields(**kw):
    base = dict(policy_number="AU-123456", claimant_name="Ana Silva", loss_date="2026-03-14",
                loss_type="auto_collision", claimed_amount=1800.0, description="Car hit while parked",
                police_report_number="77-1234", evidence_quotes=["my car was hit while parked", "1,800.00"])
    base.update(kw)
    return ClaimFields(**base)


def score(p):
    return RiskScore(probability=p, model_version="lr3", top_factors=["amount_to_limit"])


# ------------------------------------------------------------------ rules
@pytest.mark.parametrize("f,policy,s,issues,outcome,code", [
    (fields(), POLICY, score(0.05), [], "auto_approve", "R30"),
    (fields(), None, score(0.05), [], "refer_adjuster", "R01"),
    (fields(loss_date="2027-02-01"), POLICY, score(0.05), [], "recommend_deny", "R03"),
    (fields(loss_type="auto_theft"), POLICY, score(0.05), [], "recommend_deny", "R04"),
    (fields(claimed_amount=400), POLICY, score(0.05), [], "recommend_deny", "R06"),
    (fields(), POLICY, None, [], "refer_adjuster", "R10"),
    (fields(), POLICY, score(0.85), [], "refer_siu", "R11"),
    (fields(), POLICY, score(0.05), ["x"], "refer_adjuster", "R20"),
    (fields(claimed_amount=8000), POLICY, score(0.05), [], "refer_adjuster", "R31"),
])
def test_rules_table(f, policy, s, issues, outcome, code):
    d = decide(f, policy, s, issues)
    assert d.outcome == outcome and any(r.startswith(code) for r in d.reasons)


def test_payout_capped_and_deductible():
    d = decide(fields(claimed_amount=25_000), POLICY, score(0.1), [])
    assert d.payout == 19_500 and any(r.startswith("R05") for r in d.reasons)


# ------------------------------------------------------------------ validation of LLM output
def test_validate_fields_catches_hallucinated_evidence_and_formats():
    assert validate_fields(fields(), DOC, today=date(2026, 4, 1)) == []
    bad = fields(policy_number="123", loss_date="2026-05-01", claimed_amount=2500,
                 evidence_quotes=["the other driver admitted fault"])
    issues = validate_fields(bad, DOC, today=date(2026, 4, 1))
    assert any("invalid format" in i for i in issues) and any("future" in i for i in issues)
    assert any("not found in the document" in i for i in issues)
    assert any("does not appear verbatim" in i for i in issues)


# ------------------------------------------------------------------ workflow
class Bus:
    def __init__(self):
        self.sent = []

    def send(self, q, cid):
        self.sent.append(q)


def make(score_fn=lambda row: score(0.05), extracted=None, human_for_all=False):
    repo, bus, paid = wf.MemoryClaimRepo(), Bus(), []
    repo.save(ClaimState(claim_id="C1", document_url="https://st/claims/c1.pdf"))
    d = wf.Deps(repo=repo, bus=bus, read_document=lambda u: DOC, extract=lambda md: extracted or fields(),
                policies=lambda n: POLICY if n == POLICY.number else None, score=score_fn,
                summarize=lambda s: "[AI-generated summary] ...",
                pay=lambda key, amt: paid.append((key, amt)) or f"PAY-{key}", require_human_for_all=human_for_all)
    return d, repo, bus, paid


def test_straight_through_low_risk_claim_and_idempotent_redelivery():
    d, repo, bus, paid = make()
    assert wf.on_extract(d, "C1") == "extracted" and wf.on_extract(d, "C1") == "skipped"
    assert wf.on_score(d, "C1") == "scored"
    assert wf.on_decide(d, "C1") == "approved"
    assert wf.on_pay(d, "C1") == "paid" and wf.on_pay(d, "C1") == "skipped"
    assert paid == [("C1", 1300.0)] and bus.sent == ["claims-score", "claims-decide", "claims-pay"]
    events = [h["event"] for h in repo.load("C1").history]
    assert events == ["extracted", "scored", "decided", "paid"]


def test_scoring_outage_retries_then_routes_to_person_and_review_roles():
    def down(row):
        raise TimeoutError("endpoint timeout")
    d, repo, bus, paid = make(score_fn=down)
    wf.on_extract(d, "C1")
    with pytest.raises(TimeoutError):
        wf.on_score(d, "C1")                                  # Service Bus will redeliver
    assert wf.on_score(d, "C1", last_attempt=True) == "scored"
    assert wf.on_decide(d, "C1") == "awaiting_approval" and bus.sent[-1] == "claims-review"
    assert "R10 risk score unavailable" in repo.load("C1").decision.reasons
    with pytest.raises(PermissionError):
        wf.on_review(d, "C1", approver="a1", roles=set(), approve=True, note="ok")
    with pytest.raises(PermissionError):
        wf.on_review(d, "C1", approver="a1", roles={"Claims.Approver"}, approve=True, note="big", payout=15_000)
    s = wf.on_review(d, "C1", approver="a1", roles={"Claims.Approver"}, approve=True, note="checked photos")
    assert s.stage == "approved" and s.history[-1]["approver"] == "a1"
    with pytest.raises(wf.StageConflict):
        wf.on_review(d, "C1", approver="a2", roles={"Claims.Approver"}, approve=False, note="late")
    assert wf.on_pay(d, "C1") == "paid" and paid == [("C1", 1300.0)]


def test_intake_is_idempotent_per_blob_version():
    d, repo, bus, _ = make()
    a = wf.on_intake(d, "https://st/fnol/x.pdf", "0x1")
    assert wf.on_intake(d, "https://st/fnol/x.pdf", "0x1") == a
    assert wf.on_intake(d, "https://st/fnol/x.pdf", "0x2") != a
    assert len(repo.items) == 3 and repo.load(a).history[0]["event"] == "received"


def test_human_for_all_switch():
    d, repo, bus, _ = make(human_for_all=True)
    wf.on_extract(d, "C1"); wf.on_score(d, "C1")
    assert wf.on_decide(d, "C1") == "awaiting_approval"


# ------------------------------------------------------------------ risk model contract
def test_risk_model_train_and_score(tmp_path, monkeypatch):
    from ch11_multiagent.claims.risk_model import score as scoring_script
    from ch11_multiagent.claims.risk_model.train import train
    meta = train(tmp_path)
    assert meta["features"] == FEATURES and meta["auc"] > 0.6
    monkeypatch.setenv("AZUREML_MODEL_DIR", str(tmp_path))
    scoring_script.init()
    out = scoring_script.run(json.dumps({"rows": [features(fields(), POLICY),
                                                  features(fields(claimed_amount=19_000, loss_type="auto_theft",
                                                                  police_report_number=""), POLICY)]}))
    assert out[0]["model_version"] == "claims-risk-lr-3" and 0 <= out[0]["probability"] <= 1
    assert out[1]["probability"] > out[0]["probability"] and "amount_to_limit" in out[1]["top_factors"]


def test_n8n_workflow_is_wired():
    wfj = json.load(open("ch11_multiagent/n8n/claim-inquiry.json"))
    names = {n["name"] for n in wfj["nodes"]}
    targets = {c["node"] for outs in wfj["connections"].values() for kind in outs.values() for o in kind for c in o}
    assert targets <= names and set(wfj["connections"]) <= names
    assert any(n["type"].endswith("lmChatAzureOpenAi") for n in wfj["nodes"])
