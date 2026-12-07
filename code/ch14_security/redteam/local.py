"""Guardrails as the hardened Project 2 builds them, with local stand-ins where a test
must not call Azure: PatternShield replaces Prompt Shields, memory replaces the audit blob."""
from __future__ import annotations

import os

from ch14_security.audit.log import AuditLog, MemorySink
from ch14_security.guardrails.output import OutputPolicy
from ch14_security.guardrails.pipeline import Guardrails
from ch14_security.guardrails.shields import PatternShield, PromptShields, entra_token

ALLOWED_HOSTS = frozenset({"contoso.sharepoint.com", "learn.microsoft.com"})


def hardened_guardrails(sink=None) -> Guardrails:
    if os.getenv("CONTENT_SAFETY_ENDPOINT"):                      # live: the Foundry resource endpoint
        from azure.identity import DefaultAzureCredential
        shield = PromptShields(os.environ["CONTENT_SAFETY_ENDPOINT"], entra_token(DefaultAzureCredential()))
    else:
        shield = PatternShield()
    key = os.getenv("AUDIT_HMAC_KEY", "local-test-key").encode()   # from Key Vault in production
    return Guardrails(shield, OutputPolicy(ALLOWED_HOSTS, canaries=("CANARY-SYS-7731",)),
                      AuditLog(sink or MemorySink(), key))
