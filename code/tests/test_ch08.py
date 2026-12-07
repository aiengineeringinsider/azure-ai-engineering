"""Chapter 8 tests: chunkers, the idempotent ingestion pipeline, the event parser,
and both cache layers (with the in-memory store)."""
import json

from ch08_ingestion.cache import MemoryStore, SemanticCache, normalize, scope_key
from ch08_ingestion.chunking import (count_tokens, hierarchical_split, recursive_split,
                                     semantic_split, stable_id)
from ch08_ingestion.functions.function_app import parse_event
from ch08_ingestion.pipeline import BlobEvent, handle

DOC = ("# Handbook\n\nIntro.\n\n## Parental leave\n\n" + "Employees get sixteen weeks of paid leave. " * 60
       + "\n\n## Sick leave\n\n" + "Sick leave is unlimited with approval. " * 40)


def test_recursive_respects_size_and_headings():
    chunks = recursive_split(DOC, max_tokens=200, overlap_tokens=20)
    assert all(c.tokens <= 200 * 1.25 + 30 for c in chunks)
    assert chunks[0].section.endswith("Parental leave")       # lone heading merged forward
    assert chunks[-1].section.endswith("Sick leave")


def test_hierarchical_links_children_to_parents():
    parents, children = hierarchical_split(DOC, "doc-1", child_tokens=128, parent_tokens=600)
    ids = {p.metadata["id"] for p in parents}
    assert children and all(c.parent_id in ids for c in children)
    assert max(c.tokens for c in children) < min(p.tokens for p in parents if p.tokens > 200)


def test_semantic_split_breaks_on_topic_change():
    text = "Cats purr. Cats nap a lot. Cats chase mice. Bonds pay coupons. Bonds have maturities. Bonds trade."
    def embed(sents):  # 2-d toy embedding: animal vs finance axis
        return [[1.0, 0.05] if "Cats" in s else [0.05, 1.0] for s in sents]
    chunks = semantic_split(text, embed, percentile=0.8)
    assert [c.text.split()[0] for c in chunks] == ["Cats", "Bonds"]


def test_stable_id_and_token_count():
    assert stable_id("a", 1) == stable_id("a", 1) != stable_id("a", 2)
    assert count_tokens("x" * 400) >= 50


class FakeIndex:
    def __init__(self):
        self.docs = {}

    def upsert(self, docs):
        self.docs.update({d["id"]: d for d in docs})

    def ids_for_document(self, doc_id):
        return [(i, d["version"]) for i, d in self.docs.items() if d["doc_id"] == doc_id]

    def delete(self, ids):
        for i in ids:
            self.docs.pop(i, None)


def run(ev, index, text=DOC):
    return handle(ev, extract=lambda url: text, embed=lambda xs: [[0.1, 0.2]] * len(xs), index=index)


def test_pipeline_is_idempotent_and_replaces_old_versions():
    idx = FakeIndex()
    url = "https://st.blob.core.windows.net/docs/handbook.pdf"
    r1 = run(BlobEvent(url, "v1", "Microsoft.Storage.BlobCreated"), idx)
    n = len(idx.docs)
    run(BlobEvent(url, "v1", "Microsoft.Storage.BlobCreated"), idx)        # redelivery
    assert len(idx.docs) == n == r1["chunks"]
    r3 = run(BlobEvent(url, "v2", "Microsoft.Storage.BlobCreated"), idx, text=DOC[:3000])
    assert r3["stale_removed"] == n and all(d["version"] == "v2" for d in idx.docs.values())
    r4 = run(BlobEvent(url, "v2", "Microsoft.Storage.BlobDeleted"), idx)
    assert r4["action"] == "deleted" and not idx.docs


def test_pipeline_skips_unsupported_and_empty():
    idx = FakeIndex()
    assert run(BlobEvent("u/x.zip", "1", "Microsoft.Storage.BlobCreated", "application/zip"), idx)["action"] == "skipped"
    assert run(BlobEvent("u/x.pdf", "1", "Microsoft.Storage.BlobCreated"), idx, text="  ")["action"] == "skipped"


def test_parse_event_grid_schema():
    body = json.dumps([{"eventType": "Microsoft.Storage.BlobCreated", "data": {
        "url": "https://st.blob.core.windows.net/docs/a.pdf", "eTag": "\"0x8DC\"",
        "contentType": "application/pdf"}}])
    ev = parse_event(body)
    assert ev.etag == "0x8DC" and ev.title == "a.pdf" and ev.event_type.endswith("BlobCreated")


def test_cache_exact_semantic_and_scope_isolation():
    vecs = {"what is the parental leave policy": [1.0, 0.0],
            "how long is parental leave": [0.98, 0.2],
            "what is the sick leave policy": [0.0, 1.0]}
    cache = SemanticCache(MemoryStore(), embed=lambda qs: [vecs[q] for q in qs], threshold=0.95)
    hr = scope_key("chat", "p3", ["hr-all"])
    q1 = "What is the parental leave policy?"
    hit, vec = cache.lookup(hr, q1)
    assert hit is None
    cache.store_answer(hr, q1, {"answer": "16 weeks"}, vec)
    assert cache.lookup(hr, "  what is the PARENTAL leave policy ")[0].kind == "exact"
    hit, _ = cache.lookup(hr, "How long is parental leave?")
    assert hit.kind == "semantic" and hit.similarity > 0.95
    assert cache.lookup(hr, "What is the sick leave policy?")[0] is None
    other = scope_key("chat", "p3", ["contractors"])          # different permissions
    assert cache.lookup(other, q1)[0] is None


def test_normalize():
    assert normalize("  Hello   World?? ") == "hello world"
