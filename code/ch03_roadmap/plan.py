"""Turn the Chapter 2 gap analysis into a personalised 20-week schedule.

The ten two-week phases are fixed (foundations -> AI -> agents -> operations
-> capstone). What changes per reader is how the weekly hours are split inside
each phase: skills with bigger gaps get more of the phase's time, skills you
already know get a review slot only.

Usage: python -m ch03_roadmap.plan out/gaps.csv 12 > my_roadmap.md
"""
import csv
import sys
from dataclasses import dataclass

PHASES: list[tuple[str, tuple[int, ...], tuple[str, ...]]] = [
    ("Azure foundations and cost control", (4,), ("azure_core", "cost")),
    ("Networking, identity, secrets", (5,), ("networking", "identity", "keyvault")),
    ("Containers and hosting", (6,), ("containers", "aks", "fastapi")),
    ("Foundry and Azure OpenAI", (7,), ("foundry", "aoai", "ai_services")),
    ("Data engineering for LLMs", (8,), ("data_eng", "python")),
    ("Production RAG (Project 1)", (9,), ("rag", "ai_search", "langchain")),
    ("Agents, tools, MCP", (10,), ("agents", "agent_frameworks", "mcp")),
    ("Multi-agent systems (Projects 2, 3)", (11,), ("multi_agent",)),
    ("LLMOps, IaC, CI/CD (Projects 4, 5)", (12, 13), ("mlops", "llmops", "observability", "iac", "cicd")),
    ("Security, governance, capstone", (14, 15), ("security", "governance", "system_design")),
]


@dataclass
class Allocation:
    skill: str
    hours: float


def allocate(phase_skills: tuple[str, ...], gaps: dict[str, float],
             hours: float, floor: float = 0.15) -> list[Allocation]:
    """Split `hours` across skills in proportion to gap, with a review floor."""
    weights = {s: max(gaps.get(s, 0.0), 0.0) for s in phase_skills}
    total = sum(weights.values())
    n = len(phase_skills)
    if total == 0:
        return [Allocation(s, round(hours / n, 1)) for s in phase_skills]
    reserved = hours * floor
    share = hours - reserved
    return [Allocation(s, round(reserved / n + share * w / total, 1))
            for s, w in weights.items()]


def build(gaps: dict[str, float], hours_per_week: float) -> str:
    if not 10 <= hours_per_week <= 15:
        raise ValueError("the plan is calibrated for 10 to 15 hours per week")
    lines = ["# Personal 20-week Azure AI roadmap", "",
             f"Weekly budget: {hours_per_week:g} hours; lab share 70 percent.", ""]
    for i, (name, chapters, skills) in enumerate(PHASES):
        w1, w2 = 2 * i + 1, 2 * i + 2
        ch = ", ".join(str(c) for c in chapters)
        lines.append(f"## Weeks {w1}-{w2}: {name} (chapters {ch})")
        for a in allocate(skills, gaps, 2 * hours_per_week):
            lab, read = round(a.hours * 0.7, 1), round(a.hours * 0.3, 1)
            lines.append(f"- {a.skill}: {a.hours}h ({lab}h lab, {read}h reading)")
        lines.append(f"- Checkpoint (end of week {w2}): demo, commit, update skills matrix")
        lines.append("")
    return "\n".join(lines)


def main(gaps_csv: str, hours: str) -> None:
    with open(gaps_csv, newline="", encoding="utf-8") as f:
        gaps = {r["skill"]: float(r["gap"]) for r in csv.DictReader(f)}
    print(build(gaps, float(hours)))


if __name__ == "__main__":
    main(*sys.argv[1:3])
