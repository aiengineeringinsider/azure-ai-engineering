"""Stage 'score': features -> Azure Machine Learning managed online endpoint.

The model is a conventional, versioned classifier owned by the data science team
(Chapter 12). The endpoint uses Microsoft Entra authentication (auth_mode aad_token);
the caller needs the endpoint 'score' action (a custom scoring role).
"""
from __future__ import annotations

from datetime import date

import httpx

from ch11_multiagent.claims.models import ClaimFields, Policy, RiskScore

LOSS_TYPES = ["auto_collision", "auto_glass", "auto_theft", "property_water", "property_fire", "other"]
FEATURES = ["amount_to_limit", "days_into_policy", "has_police_report", "description_words",
            *[f"type_{t}" for t in LOSS_TYPES]]
ML_SCOPE = "https://ml.azure.com/.default"


def features(f: ClaimFields, p: Policy) -> dict[str, float]:
    try:
        days = (date.fromisoformat(f.loss_date) - date.fromisoformat(p.active_from)).days
    except ValueError:
        days = -1
    row = {"amount_to_limit": round(f.claimed_amount / p.limit, 4) if p.limit else 0.0,
           "days_into_policy": float(days), "has_police_report": float(bool(f.police_report_number)),
           "description_words": float(len(f.description.split()))}
    row.update({f"type_{t}": float(f.loss_type == t) for t in LOSS_TYPES})
    return row


class AzureMLScorer:
    def __init__(self, scoring_uri: str, credential, deployment: str | None = None, timeout: float = 10.0) -> None:
        self.uri, self.cred, self.deployment = scoring_uri, credential, deployment
        self.http = httpx.Client(timeout=timeout)

    def score(self, row: dict[str, float]) -> RiskScore:
        headers = {"Authorization": f"Bearer {self.cred.get_token(ML_SCOPE).token}",
                   "Content-Type": "application/json"}
        if self.deployment:                       # pin a deployment, e.g. during a blue-green rollout
            headers["azureml-model-deployment"] = self.deployment
        r = self.http.post(self.uri, json={"rows": [row]}, headers=headers)
        r.raise_for_status()
        out = r.json()[0]
        return RiskScore(probability=out["probability"], model_version=out["model_version"],
                         top_factors=out["top_factors"])
