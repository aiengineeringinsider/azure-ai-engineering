"""Section 7.7: content filtering signals and Content Safety calls, keyless.

- Prompt Shields: detect jailbreaks in user input and indirect attacks in documents.
- Text analysis: harm-category severities for custom thresholds.
- classify_openai_error: turn Azure OpenAI filter results into stable application errors.
"""
from dataclasses import dataclass

import httpx

from common.clients import credential
from common.settings import get_settings

CS_SCOPE = "https://cognitiveservices.azure.com/.default"
SHIELD_API = "2024-09-01"


@dataclass
class ShieldResult:
    user_attack: bool
    document_attacks: list[bool]

    @property
    def blocked(self) -> bool:
        return self.user_attack or any(self.document_attacks)


def shield_prompt(user_prompt: str, documents: list[str], http: httpx.Client | None = None) -> ShieldResult:
    """POST /contentsafety/text:shieldPrompt on the Foundry resource endpoint."""
    token = credential().get_token(CS_SCOPE).token
    http = http or httpx.Client(timeout=10)
    r = http.post(
        f"{get_settings().services_endpoint}contentsafety/text:shieldPrompt",
        params={"api-version": SHIELD_API},
        headers={"Authorization": f"Bearer {token}"},
        json={"userPrompt": user_prompt, "documents": documents},
    )
    r.raise_for_status()
    body = r.json()
    return ShieldResult(
        user_attack=body["userPromptAnalysis"]["attackDetected"],
        document_attacks=[d["attackDetected"] for d in body.get("documentsAnalysis", [])],
    )


def harm_severities(text: str) -> dict[str, int]:
    """Severity per category (0, 2, 4, 6 by default) for app-specific thresholds."""
    from azure.ai.contentsafety import ContentSafetyClient
    from azure.ai.contentsafety.models import AnalyzeTextOptions

    client = ContentSafetyClient(get_settings().services_endpoint, credential())
    result = client.analyze_text(AnalyzeTextOptions(text=text))
    return {c.category: c.severity for c in result.categories_analysis}


@dataclass
class FilterOutcome:
    status: int          # HTTP status your API returns
    code: str            # stable code for clients and dashboards
    retryable: bool


def classify_openai_error(exc: Exception) -> FilterOutcome:
    """Map Azure OpenAI errors to application outcomes.

    A filtered *prompt* fails with HTTP 400 and error code `content_filter`;
    429 is throttling (retry after `retry-after-ms`); 5xx is transient.
    """
    status = getattr(exc, "status_code", None)
    code = (getattr(exc, "code", None) or "")
    if status == 400 and code == "content_filter":
        return FilterOutcome(422, "input_blocked_by_policy", False)
    if status == 429:
        return FilterOutcome(503, "model_capacity", True)
    if status in (401, 403):
        return FilterOutcome(500, "identity_misconfigured", False)
    if status and status >= 500:
        return FilterOutcome(503, "model_unavailable", True)
    return FilterOutcome(500, "unexpected", False)


def output_was_filtered(resp) -> bool:
    """A filtered *completion* is not an exception: the response is incomplete."""
    details = getattr(resp, "incomplete_details", None)
    return getattr(resp, "status", "") == "incomplete" and getattr(details, "reason", "") == "content_filter"
