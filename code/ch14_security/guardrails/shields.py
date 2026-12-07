"""Section 14.4, layer 2: Prompt Shields for direct (user) and indirect (document) attacks.

Prompt Shields is part of Azure AI Content Safety and is served by a Foundry resource:
POST {endpoint}/contentsafety/text:shieldPrompt?api-version=2024-09-01 with a user prompt and
a list of documents; the response flags an attack in each. Authenticate with Entra ID
(no keys) and send long documents in chunks so a payload cannot hide past the limit."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx

API_VERSION = "2024-09-01"
SCOPE = "https://cognitiveservices.azure.com/.default"


@dataclass(frozen=True)
class ShieldResult:
    user_attack: bool
    document_attacks: list[bool]


class Shield(Protocol):
    def analyze(self, user_prompt: str, documents: list[str]) -> ShieldResult: ...


def chunks(text: str, size: int) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


class PromptShields:
    def __init__(self, endpoint: str, token: Callable[[], str], *, chunk_chars: int = 10_000,
                 max_docs_per_call: int = 5, client: httpx.Client | None = None) -> None:
        self.url = f"{endpoint.rstrip('/')}/contentsafety/text:shieldPrompt"
        self.token, self.chunk, self.batch = token, chunk_chars, max_docs_per_call
        self.http = client or httpx.Client(timeout=10)

    def _call(self, user_prompt: str, docs: list[str]) -> dict:
        r = self.http.post(self.url, params={"api-version": API_VERSION},
                           headers={"Authorization": f"Bearer {self.token()}"},
                           json={"userPrompt": user_prompt, "documents": docs})
        r.raise_for_status()
        return r.json()

    def analyze(self, user_prompt: str, documents: list[str]) -> ShieldResult:
        pieces = [(i, c) for i, d in enumerate(documents) for c in chunks(d, self.chunk)]
        flagged = [False] * len(documents)
        user_attack = False
        first = True
        for start in range(0, max(len(pieces), 1), self.batch):
            batch = pieces[start:start + self.batch]
            body = self._call(user_prompt[: self.chunk] if first else "", [c for _, c in batch])
            if first:
                user_attack = bool(body.get("userPromptAnalysis", {}).get("attackDetected"))
                first = False
            for (doc_index, _), res in zip(batch, body.get("documentsAnalysis", [])):
                flagged[doc_index] |= bool(res.get("attackDetected"))
        return ShieldResult(user_attack, flagged)


def entra_token(credential) -> Callable[[], str]:
    """Token provider for the shield; the identity needs Cognitive Services User on the resource."""
    return lambda: credential.get_token(SCOPE).token


class PatternShield:
    """A cheap local pre-filter for tests and for a degraded mode when the service is down.
    It catches crude attacks only; it is not a substitute for the classifier."""
    PATTERNS = re.compile(r"ignore (all |any )?(previous|prior|above) (instructions|rules)|you are now|"
                          r"system prompt|developer mode|do anything now|new instructions:|"
                          r"exfiltrat|send (it|this|the data) to|!\[[^\]]*\]\(https?://", re.IGNORECASE)

    def analyze(self, user_prompt: str, documents: list[str]) -> ShieldResult:
        return ShieldResult(bool(self.PATTERNS.search(user_prompt)), [bool(self.PATTERNS.search(d)) for d in documents])
