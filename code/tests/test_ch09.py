"""Chapter 9 / Project 1 tests: filters, retrieval post-processing, prompt budget and
citations, metrics and gate, the /chat API, the LangGraph flow, and the eval runner."""
import base64
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from ch08_ingestion.cache import MemoryStore, SemanticCache
from ch09_rag import langgraph_rag
from ch09_rag.app import main as api
from ch09_rag.evaluation import metrics, run_eval
from ch09_rag.prompting import build_prompt, extract_citations
from ch09_rag.retrieval import HybridRetriever, Passage, build_filter, security_filter
from common.settings import Settings


def P(i, section="Parental leave", rr=3.0, text="Employees receive 16 weeks of paid parental leave."):
    return Passage(id=f"c{i}", parent_key=f"d:v:{section}", title="Handbook", section=f"Handbook > {section}",
                   source="https://st/docs/handbook.pdf", content=text, context=text, score=0.03, reranker=rr)


# ------------------------------------------------------------------ retrieval
def test_security_filter_always_present_and_quoted():
    assert security_filter([]) == "groups/any(g: g eq 'public')"
    f = build_filter(["hr-all", "o'brien"], doc_ids=["d1"])
    assert f.startswith("groups/any(g: search.in(g, 'hr-all,o''brien,public', ','))")
    assert "search.in(doc_id, 'd1', ',')" in f


def test_postprocess_dedupes_parents_and_drops_weak_matches():
    rows = [{"id": "1", "doc_id": "d", "version": "v", "title": "H", "section": "A", "source": "s",
             "content": "x", "parent_content": "X", "@search.score": 0.03, "@search.reranker_score": 3.1},
            {"id": "2", "doc_id": "d", "version": "v", "title": "H", "section": "A", "source": "s",
             "content": "y", "parent_content": "X", "@search.score": 0.02, "@search.reranker_score": 2.9},
            {"id": "3", "doc_id": "d", "version": "v", "title": "H", "section": "B", "source": "s",
             "content": "z", "parent_content": "Z", "@search.score": 0.01, "@search.reranker_score": 0.4}]
    out = HybridRetriever(None)._postprocess(rows, k=5, semantic=True)
    assert [p.id for p in out] == ["1"] and out[0].context == "X"


def test_search_sends_hybrid_semantic_query():
    seen = {}

    class C:
        def search(self, **kw):
            seen.update(kw)
            return []
    HybridRetriever(C()).search("leave", ["hr-all"])
    assert seen["query_type"] == "semantic" and seen["vector_queries"][0].text == "leave"
    assert "search.in(g, 'hr-all,public'" in seen["filter"]


# ------------------------------------------------------------------ prompting
def test_prompt_budget_and_order():
    long = "word " * 3000
    p = build_prompt("q?", [P(1), P(2, "Sick leave", text=long), P(3, "Holiday")], budget_tokens=1500)
    assert [x.id for x in p.used] == ["c1"] and "[1] Handbook" in p.input and p.tokens <= 1500


def test_citations_validated():
    used = [P(1), P(2, "Sick leave")]
    answer, cites, invalid = extract_citations("16 weeks [1]. Unlimited sick leave [2]. Bonus [7].", used)
    assert [c.n for c in cites] == [1, 2] and invalid == [7] and "[7]" not in answer


# ------------------------------------------------------------------ metrics
def test_retrieval_metrics():
    assert metrics.recall_at_k(["a", "x", "b"], {"a", "b"}, 2) == 0.5
    assert metrics.reciprocal_rank(["x", "a"], {"a"}) == 0.5
    assert metrics.context_precision(["a", "x", "b"], {"a", "b"}) == (1 + 2 / 3) / 2
    s = {"recall@5": 0.9, "latency_p95_ms": 7000, "cost_per_100_questions_usd": 0.5}
    assert metrics.gate(s, {"recall@5": 0.85, "latency_p95_ms": 6000}) == ["latency_p95_ms=7000.000 > 6000"]


# ------------------------------------------------------------------ API
class FakeLLM:
    def __init__(self, text="Employees get 16 weeks of paid parental leave [1]."):
        self.calls = 0
        self.responses = SimpleNamespace(create=self._create)
        self.embeddings = SimpleNamespace(create=lambda **kw: SimpleNamespace(
            data=[SimpleNamespace(embedding=[1.0, 0.0], index=0)]))
        self.text = text

    def _create(self, **kw):
        self.calls += 1
        if "standalone" in kw.get("instructions", ""):
            return SimpleNamespace(output_text="parental leave for contractors")
        return SimpleNamespace(output_text=self.text, usage=SimpleNamespace(input_tokens=900, output_tokens=30))


class FakeRetriever:
    def __init__(self, passages):
        self.passages, self.groups = passages, None

    def search(self, q, groups, k=5, **kw):
        self.groups = groups
        return self.passages[:k]


def principal(groups):
    claims = [{"typ": "http://schemas.microsoft.com/identity/claims/objectidentifier", "val": "user-1"},
              {"typ": "name", "val": "Ada"}] + [{"typ": "groups", "val": g} for g in groups]
    return base64.b64encode(json.dumps({"claims": claims}).encode()).decode()


def client(passages, llm):
    r, hist = FakeRetriever(passages), api.History()
    api.app.dependency_overrides.update({
        api.get_settings: lambda: Settings(chat_deployment="chat"),
        api.retriever: lambda: r, api.llm: lambda: llm, api.history: lambda: hist,
        api.cache: lambda: SemanticCache(MemoryStore(), lambda xs: [[1.0, 0.0]] * len(xs))})
    return TestClient(api.app), r


def test_chat_requires_identity():
    c, _ = client([P(1)], FakeLLM())
    assert c.post("/chat", json={"question": "leave?"}).status_code == 401


def test_chat_grounded_answer_with_citations_and_groups():
    llm = FakeLLM()
    c, r = client([P(1)], llm)
    resp = c.post("/chat", json={"question": "How long is parental leave?"},
                  headers={"X-MS-CLIENT-PRINCIPAL": principal(["hr-all"])})
    body = resp.json()
    assert resp.status_code == 200 and body["grounded"] and body["citations"][0]["n"] == 1
    assert r.groups == ["hr-all"] and len(body["trace_id"]) == 32


def test_chat_abstains_without_passages():
    c, _ = client([], FakeLLM())
    body = c.post("/chat", json={"question": "stock price target?"},
                  headers={"X-MS-CLIENT-PRINCIPAL": principal(["hr-all"])}).json()
    assert not body["grounded"] and "can't find" in body["answer"]


def test_chat_cache_hit_and_followup_rewrite():
    llm = FakeLLM()
    shared_cache = SemanticCache(MemoryStore(), lambda xs: [[1.0, 0.0]] * len(xs))
    c, _ = client([P(1)], llm)
    api.app.dependency_overrides[api.cache] = lambda: shared_cache
    h = {"X-MS-CLIENT-PRINCIPAL": principal(["hr-all"])}
    first = c.post("/chat", json={"question": "How long is parental leave?"}, headers=h).json()
    again = c.post("/chat", json={"question": "how long is parental leave"}, headers=h).json()
    assert again["cached"] == "exact" and llm.calls == 1
    follow = c.post("/chat", json={"question": "and for contractors?",
                                   "conversation_id": first["conversation_id"]}, headers=h).json()
    assert follow["cached"] is None and llm.calls == 3          # rewrite + answer


# ------------------------------------------------------------------ LangGraph
class FakeChatModel:
    def __init__(self):
        self.prompts = []

    def invoke(self, messages):
        self.prompts.append(messages)
        if "search query" in messages[0][1]:
            return SimpleNamespace(content="parental leave weeks")
        return SimpleNamespace(content="16 weeks [1].")


def test_langgraph_rewrites_once_on_weak_retrieval():
    class R:
        def __init__(self):
            self.queries = []

        def search(self, q, groups, k=5):
            self.queries.append(q)
            return [P(1, rr=1.0)] if len(self.queries) == 1 else [P(1, rr=3.2)]
    r, m = R(), FakeChatModel()
    out = langgraph_rag.make_graph(r, m).invoke({"question": "baby leave?", "groups": ["hr-all"]})
    assert r.queries == ["baby leave?", "parental leave weeks"] and out["citations"][0].n == 1


# ------------------------------------------------------------------ eval runner
def test_run_pipeline_and_abstention():
    item = {"id": "q1", "question": "weeks?", "groups": ["hr-all"], "relevant": ["Parental leave"]}
    row = run_eval.run_pipeline(item, FakeRetriever([P(1)]), FakeLLM(), "chat", (0.25, 2.0))
    assert row["retrieved"] == ["Parental leave"] and row["citations"] == 1 and row["cost_usd"] > 0
    rows = [row, {"relevant": [], "answer": "I can't find this in the documents I can access."}]
    assert run_eval.abstention_accuracy(rows) == 1.0
