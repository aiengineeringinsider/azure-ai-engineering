"""Section 14.4: the layered guardrails pipeline.

    input validation -> Prompt Shields -> [model] -> tool authorization -> business rules -> output validation

Each layer is cheap, independent, and fails closed. A layer that blocks says which layer
and why, writes one audit event, and marks the current span, so the security team can see
attack attempts in the same traces the platform team uses (Chapter 12). Tool authorization
is the Chapter 10 policy middleware; this module adds the layers around it."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from opentelemetry import trace

from ch14_security.audit.log import AuditEvent, AuditLog, digest
from ch14_security.guardrails.output import OutputPolicy
from ch14_security.guardrails.shields import Shield
from ch14_security.guardrails.text import clean_text

BusinessRule = Callable[[str], str | None]           # returns a reason to block, or None


@dataclass
class Verdict:
    allowed: bool
    text: str
    layer: str = ""
    reason: str = ""
    findings: list[str] = field(default_factory=list)


class Guardrails:
    def __init__(self, shield: Shield, output: OutputPolicy, audit: AuditLog, *,
                 rules: list[BusinessRule] = (), max_input_chars: int = 8000, fail_closed: bool = True) -> None:
        self.shield, self.output, self.audit, self.rules = shield, output, audit, list(rules)
        self.max_input, self.fail_closed = max_input_chars, fail_closed

    def _record(self, actor: str, resource: str, layer: str, decision: str, reason: str, evidence) -> None:
        span = trace.get_current_span()
        span.add_event("guardrail", {"guardrail.layer": layer, "guardrail.decision": decision,
                                     "guardrail.reason": reason[:200]})
        if decision != "allow":
            span.set_attribute("app.guardrail.blocked", decision == "block")
        self.audit.append(AuditEvent(action=f"guardrail.{layer}", actor=actor, resource=resource,
                                     decision=decision, layer=layer, reason=reason[:300],
                                     details_sha256=digest(evidence)))

    def check_input(self, text: str, *, actor: str, resource: str) -> Verdict:
        cleaned = clean_text(text, max_chars=self.max_input)
        if cleaned.suspicious:
            self._record(actor, resource, "input", "block", ";".join(cleaned.findings), text)
            return Verdict(False, "", "input", "hidden or reordered characters", cleaned.findings)
        try:
            result = self.shield.analyze(cleaned.text, [])
        except Exception as exc:  # noqa: BLE001 - any shield failure takes the fail-closed path
            if self.fail_closed:
                self._record(actor, resource, "shield", "block", f"shield unavailable: {type(exc).__name__}", text)
                return Verdict(False, "", "shield", "safety check unavailable, try again", cleaned.findings)
            result = None
        if result and result.user_attack:
            self._record(actor, resource, "shield", "block", "user prompt attack", text)
            return Verdict(False, "", "shield", "request looks like a prompt attack", cleaned.findings)
        for rule in self.rules:
            if reason := rule(cleaned.text):
                self._record(actor, resource, "rule", "block", reason, text)
                return Verdict(False, "", "rule", reason, cleaned.findings)
        return Verdict(True, cleaned.text, findings=cleaned.findings)

    def filter_documents(self, user_prompt: str, docs: list[dict], *, actor: str, resource: str) -> list[dict]:
        """Drop retrieved passages that carry an indirect attack; clean the rest."""
        cleaned = [{**d, "text": clean_text(d["text"], max_chars=20_000).text} for d in docs]
        if not cleaned:
            return []
        try:
            flags = self.shield.analyze(user_prompt, [d["text"] for d in cleaned]).document_attacks
        except Exception as exc:  # noqa: BLE001 - same fail-closed rule for documents
            if self.fail_closed:
                self._record(actor, resource, "shield", "block", f"shield unavailable: {type(exc).__name__}", docs)
                return []
            flags = [False] * len(cleaned)
        kept = []
        for d, attack in zip(cleaned, flags):
            if attack:
                self._record(actor, resource, "shield", "block", f"indirect attack in {d.get('title', '?')}", d)
            else:
                kept.append(d)
        return kept

    def check_output(self, text: str, *, actor: str, resource: str) -> Verdict:
        res = self.output.check(text)
        if res.blocked:
            self._record(actor, resource, "output", "block", ";".join(res.findings), text)
            return Verdict(False, "", "output", "response withheld by output policy", res.findings)
        if res.findings:
            self._record(actor, resource, "output", "redact", ";".join(res.findings), text)
        return Verdict(True, res.text, findings=res.findings)
