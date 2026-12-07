from ch02_postings.analyze import demand_scores, gap_analysis, parse_posting, tag
from ch03_roadmap.plan import PHASES, allocate, build

POSTING = """Senior Azure AI Engineer
Build RAG solutions with Azure OpenAI and Azure AI Search.
Deploy services on AKS with Terraform and GitHub Actions.
Preferred qualifications
Experience with Semantic Kernel or LangGraph.
"""


def test_required_vs_preferred_tagging():
    t = tag(parse_posting("p1", POSTING))
    assert t["rag"] == 2 and t["aoai"] == 2 and t["ai_search"] == 2
    assert t["aks"] == 2 and t["iac"] == 2 and t["cicd"] == 2
    assert t["agent_frameworks"] == 1 and t["langchain"] == 1
    assert t["mcp"] == 0


def test_gap_orders_high_demand_low_skill_first():
    tags = [tag(parse_posting("p1", POSTING))] * 3
    rows = gap_analysis(demand_scores(tags), {"rag": 3, "aks": 0})
    by = {r["skill"]: r for r in rows}
    assert by["rag"]["gap"] == 0.0
    assert by["aks"]["gap"] == 3.0
    assert rows[0]["gap"] >= rows[-1]["gap"]


def test_allocation_keeps_total_and_floor():
    alloc = allocate(("rag", "ai_search"), {"rag": 3.0, "ai_search": 0.0}, 24)
    assert abs(sum(a.hours for a in alloc) - 24) < 0.2
    assert min(a.hours for a in alloc) > 0


def test_twenty_weeks_ten_phases():
    assert len(PHASES) == 10
    plan = build({}, 12)
    assert "Weeks 19-20" in plan and plan.count("## Weeks") == 10
