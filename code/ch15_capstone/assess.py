"""Section 15.5: the final skills-matrix self-assessment.

The same 28 competencies and 0-3 scale as Chapters 2 and 3, now with a rule that keeps the
assessment honest: a level of 2 or more needs a link to evidence. The report compares the
start of the roadmap with today, per capability, and checks readiness against the three
role profiles of Chapter 1."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

CAPABILITIES = {
    "Foundation": ["python", "fastapi", "system_design"],
    "Cloud": ["azure_core", "networking", "identity", "keyvault", "containers", "aks", "cost"],
    "LLM": ["foundry", "aoai", "ai_services", "data_eng", "rag", "ai_search", "langchain"],
    "Agents": ["agents", "agent_frameworks", "mcp", "multi_agent"],
    "MLOps/LLMOps": ["mlops", "llmops", "observability"],
    "Production": ["iac", "cicd", "security", "governance"],
}
ROLES = {   # minimum level per competency for an interview-ready mid-to-senior candidate
    "Azure AI Engineer": {"python": 2, "fastapi": 2, "foundry": 2, "aoai": 2, "rag": 2, "ai_search": 2,
                          "agents": 2, "llmops": 2, "identity": 2, "containers": 2},
    "AI Cloud Engineer": {"azure_core": 2, "networking": 2, "identity": 2, "containers": 2, "iac": 2, "cicd": 2,
                          "observability": 2, "security": 2, "foundry": 2, "cost": 2},
    "AI Solutions Architect": {"system_design": 3, "networking": 2, "identity": 2, "rag": 2, "agents": 2,
                               "security": 2, "governance": 2, "cost": 2, "llmops": 2},
}


@dataclass(frozen=True)
class Rating:
    skill: str
    level: int
    evidence: str = ""


def read(path: str | Path) -> dict[str, Rating]:
    with open(path, newline="", encoding="utf-8") as f:
        return {r["skill"]: Rating(r["skill"], max(0, min(3, int(r["level"]))), (r.get("evidence") or "").strip())
                for r in csv.DictReader(f)}


def unsupported(ratings: dict[str, Rating]) -> list[str]:
    return [f"{r.skill}: level {r.level} without evidence" for r in ratings.values() if r.level >= 2 and not r.evidence]


def by_capability(start: dict[str, Rating], end: dict[str, Rating]) -> list[tuple[str, float, float]]:
    def avg(rs, keys):
        return round(sum(rs[k].level if k in rs else 0 for k in keys) / len(keys), 2)
    return [(cap, avg(start, keys), avg(end, keys)) for cap, keys in CAPABILITIES.items()]


def effective(r: Rating | None) -> int:
    """A claim of 2 or more without evidence counts as 1: guided, not independent."""
    if r is None:
        return 0
    return r.level if r.level < 2 or r.evidence else 1


def readiness(end: dict[str, Rating]) -> dict[str, list[str]]:
    """Per role, the competencies still below the bar (empty list: ready)."""
    return {role: [f"{k} {effective(end.get(k))}/{need}" for k, need in reqs.items() if effective(end.get(k)) < need]
            for role, reqs in ROLES.items()}
