"""Skill taxonomy used to tag Azure AI job postings.

Each skill maps to the book chapter that teaches it and to regular
expressions that catch the many ways postings spell the same thing
("AOAI", "Azure OpenAI Service", "OpenAI on Azure").
"""
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Skill:
    key: str
    label: str
    chapter: int
    patterns: tuple[str, ...]
    compiled: tuple[re.Pattern, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "compiled",
                           tuple(re.compile(p, re.IGNORECASE) for p in self.patterns))

    def matches(self, text: str) -> bool:
        return any(p.search(text) for p in self.compiled)


SKILLS: tuple[Skill, ...] = (
    Skill("python", "Python", 1, (r"\bpython\b",)),
    Skill("fastapi", "FastAPI / REST APIs", 1, (r"\bfastapi\b", r"\brest(ful)? api", r"\bapi design")),
    Skill("azure_core", "Azure fundamentals", 4, (r"\bazure\b(?! (openai|ai|ml|devops|functions|kubernetes))", r"\barm templates?\b")),
    Skill("networking", "Private networking", 5, (r"private endpoints?", r"\bvnet", r"private link", r"network security")),
    Skill("identity", "Entra ID / managed identity", 5, (r"\bentra\b", r"azure ad\b", r"managed identit", r"\brbac\b", r"\boauth", r"\boidc\b")),
    Skill("keyvault", "Key Vault / secrets", 5, (r"key ?vault", r"secrets? management")),
    Skill("containers", "Docker / Container Apps", 6, (r"\bdocker\b", r"container apps?", r"\bcontaineri[sz]")),
    Skill("aks", "AKS / Kubernetes", 6, (r"\baks\b", r"kubernetes", r"\bhelm\b")),
    Skill("foundry", "Microsoft Foundry", 7, (r"\bfoundry\b", r"ai studio")),
    Skill("aoai", "Azure OpenAI", 7, (r"azure open ?ai", r"\baoai\b", r"\bgpt-?\d", r"openai")),
    Skill("ai_services", "Foundry Tools (Doc Intelligence, Speech...)", 7, (r"document intelligence", r"form recognizer", r"cognitive services", r"ai services", r"speech", r"computer vision", r"content understanding")),
    Skill("data_eng", "Data pipelines for LLMs", 8, (r"data pipelines?", r"\betl\b", r"event grid", r"service bus", r"event hubs?", r"data factory", r"\bcosmos", r"azure sql", r"\bredis\b")),
    Skill("rag", "RAG", 9, (r"\brag\b", r"retrieval[- ]augmented", r"grounding")),
    Skill("ai_search", "Azure AI Search / vector search", 9, (r"ai search", r"cognitive search", r"vector (search|database|store)", r"\bembeddings?\b", r"hybrid search", r"semantic rank")),
    Skill("langchain", "LangChain / LangGraph", 9, (r"langchain", r"langgraph", r"llamaindex")),
    Skill("agents", "AI agents", 10, (r"\bagent(s|ic)?\b", r"agent service", r"tool calling", r"function calling")),
    Skill("agent_frameworks", "Agent Framework / Semantic Kernel", 10, (r"agent framework", r"semantic kernel", r"autogen", r"crewai")),
    Skill("mcp", "Model Context Protocol", 10, (r"\bmcp\b", r"model context protocol")),
    Skill("multi_agent", "Multi-agent orchestration", 11, (r"multi[- ]agent", r"orchestrat")),
    Skill("mlops", "MLOps / Azure ML", 12, (r"\bmlops\b", r"azure (ml|machine learning)", r"\bmlflow\b", r"model registry")),
    Skill("llmops", "LLMOps / evaluation", 12, (r"\bllmops\b", r"\bevaluat", r"\bevals?\b", r"prompt (management|versioning)")),
    Skill("observability", "Observability", 12, (r"observability", r"opentelemetry", r"app(lication)? insights", r"azure monitor", r"\btracing\b", r"log analytics")),
    Skill("iac", "Terraform / Bicep (IaC)", 13, (r"terraform", r"\bbicep\b", r"infrastructure as code", r"\biac\b")),
    Skill("cicd", "CI/CD", 13, (r"ci/?cd", r"github actions", r"azure devops", r"pipelines?\b")),
    Skill("security", "AI security", 14, (r"prompt injection", r"security", r"zero[- ]trust", r"defender", r"\bwaf\b")),
    Skill("governance", "Responsible AI / governance", 14, (r"responsible ai", r"governance", r"\bpurview\b", r"compliance", r"azure policy")),
    Skill("system_design", "System design", 15, (r"system design", r"architect", r"scalab", r"high availability", r"distributed systems?")),
    Skill("cost", "Cost / FinOps", 4, (r"\bcost\b", r"finops", r"token (usage|budget)")),
)

SKILL_BY_KEY = {s.key: s for s in SKILLS}
