"""Section 15.7: resume bullets that survive a senior interviewer.

A strong bullet says what you built, the result in a number, and how, in one line. A
reviewer then asks about each number, so every bullet must point to evidence you can show.
The checker flags the patterns that make a bullet forgettable: no number, a weak opening,
buzzwords instead of mechanisms, and length."""
from __future__ import annotations

import re
from dataclasses import dataclass

WEAK_OPENINGS = ("responsible for", "worked on", "helped", "assisted", "participated", "involved in", "tasked with")
BUZZWORDS = ("cutting-edge", "synergy", "leveraged ai", "revolutionary", "state-of-the-art", "game-changing",
             "world-class", "seamless")
NUMBER = re.compile(r"\d")


@dataclass(frozen=True)
class Bullet:
    verb: str          # Built, Cut, Designed, Led, Shipped, Reduced ...
    what: str          # the system, in the reader's words
    result: str        # the measured outcome, with a number
    how: str           # the mechanism that produced it
    evidence: str = "" # link to the repo, report, or dashboard

    def text(self) -> str:
        return f"{self.verb} {self.what}, {self.result}, by {self.how}."


def check(line: str, *, evidence: str = "", max_chars: int = 200) -> list[str]:
    low = line.lower().strip()
    problems = []
    if low.startswith(WEAK_OPENINGS):
        problems.append("weak opening: start with what you did (Built, Cut, Designed)")
    if not NUMBER.search(line):
        problems.append("no number: add the measured result (latency, cost, accuracy, volume, time)")
    problems += [f"buzzword: {b}" for b in BUZZWORDS if b in low]
    if len(line) > max_chars:
        problems.append(f"too long: {len(line)} characters, keep under {max_chars}")
    if not evidence:
        problems.append("no evidence link: every number will be questioned")
    return problems


EXAMPLES = [
    Bullet("Built", "a RAG assistant over 40,000 policy documents on Azure AI Search and Foundry",
           "raising grounded-answer rate from 71% to 93% on a 300-question evaluation set",
           "hybrid retrieval, semantic ranking, and citation checks gated in CI", "https://github.com/you/rag-chat"),
    Bullet("Cut", "LLM cost per request for the support assistant",
           "by 46% at unchanged quality", "routing simple questions to a smaller deployment and caching embeddings",
           "https://github.com/you/ai-observability"),
    Bullet("Shipped", "a private, keyless multi-agent research system on Container Apps",
           "red-team attack success falling from 100% to 0% on 12 of 13 cases",
           "document shields, spotlighting, output validation, and a red-team gate", "https://github.com/you/research-agents"),
]
