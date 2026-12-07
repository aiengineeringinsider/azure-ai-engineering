"""Sections 15.3 and 15.6: portfolio strategy, and mapping the portfolio back to postings.

The question a hiring manager asks of a portfolio is the question this module answers:
for the skills this posting requires, where is the evidence? Coverage counts a required
skill as covered only when a project proves it at level 2 or higher with an artifact a
reviewer can open. The next-project advisor ranks candidate projects by how much
demand-weighted gap they would close, which is how to decide what to build first."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ch02_postings.analyze import Posting, demand_scores, tag
from ch02_postings.taxonomy import SKILL_BY_KEY

REQUIRED_ARTIFACTS = {"readme", "architecture"}


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    chapter: int
    url: str
    skills: dict[str, int]
    artifacts: tuple[str, ...] = ()

    def problems(self) -> list[str]:
        out = [f"{self.id}: unknown skill {k}" for k in self.skills if k not in SKILL_BY_KEY]
        out += [f"{self.id}: missing {a}" for a in sorted(REQUIRED_ARTIFACTS - set(self.artifacts))]
        if any(v >= 3 for v in self.skills.values()) and not {"eval_report", "runbook", "dashboard"} & set(self.artifacts):
            out.append(f"{self.id}: level 3 claims need production evidence (eval report, runbook, or dashboard)")
        return out


def load(path: str | Path) -> list[Project]:
    data = yaml.safe_load(Path(path).read_text())
    return [Project(**{**p, "artifacts": tuple(p.get("artifacts", ()))}) for p in data["projects"]]


def evidence(projects: list[Project]) -> dict[str, tuple[int, str]]:
    """Best level per skill and the project that proves it."""
    best: dict[str, tuple[int, str]] = {}
    for p in projects:
        for k, lvl in p.skills.items():
            if lvl > best.get(k, (0, ""))[0]:
                best[k] = (lvl, p.id)
    return best


@dataclass
class Match:
    posting: str
    title: str
    required: list[str]
    covered: list[str]
    missing: list[str]
    preferred_covered: list[str] = field(default_factory=list)

    @property
    def score(self) -> float:
        return round(len(self.covered) / max(len(self.required), 1), 2)


def match(posting: Posting, projects: list[Project], *, min_level: int = 2) -> Match:
    tags, ev = tag(posting), evidence(projects)
    required = sorted(k for k, v in tags.items() if v == 2)
    preferred = sorted(k for k, v in tags.items() if v == 1)
    ok = {k for k, (lvl, _) in ev.items() if lvl >= min_level}
    return Match(posting.name, posting.title, required, [k for k in required if k in ok],
                 [k for k in required if k not in ok], [k for k in preferred if k in ok])


def next_project(postings: list[Posting], projects: list[Project], candidates: dict[str, dict[str, int]]) -> list[tuple[str, float]]:
    """Rank candidate projects (name -> skills they would prove) by demand-weighted gap closed."""
    demand = demand_scores([tag(p) for p in postings])
    have = {k: lvl for k, (lvl, _) in evidence(projects).items()}
    scores = []
    for name, skills in candidates.items():
        gain = sum(demand[k] * max(0, min(lvl, 3) - have.get(k, 0)) for k, lvl in skills.items())
        scores.append((name, round(gain, 3)))
    return sorted(scores, key=lambda x: -x[1])


def to_markdown(matches: list[Match], projects: list[Project]) -> str:
    ev = evidence(projects)
    lines = ["| Posting | Match | Missing (required) |", "|---|---|---|"]
    lines += [f"| {m.title} | {m.score:.0%} | {', '.join(m.missing) or '-'} |" for m in matches]
    lines += ["", "| Skill | Level | Evidence |", "|---|---|---|"]
    lines += [f"| {SKILL_BY_KEY[k].label} | {lvl} | {pid} |" for k, (lvl, pid) in sorted(ev.items())]
    return "\n".join(lines)
