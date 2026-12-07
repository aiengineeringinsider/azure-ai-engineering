"""Section 9.2 and 9.3: hybrid retrieval with semantic ranking, metadata filters, and
security trimming against the index defined in ch08_ingestion/index_schema.py.

One request does all of it: BM25 over `content`/`title`/`section`, vector search over
`content_vector` (vectorized by the service), Reciprocal Rank Fusion, then the semantic
ranker re-scores the fused top 50. Filters apply to both the keyword and vector parts.
"""
from dataclasses import dataclass, field

from azure.search.documents.models import QueryCaptionType, QueryType, VectorizableTextQuery


@dataclass
class Passage:
    id: str
    parent_key: str                 # parent section identity, for deduplication
    title: str
    section: str
    source: str
    content: str                    # matched child chunk
    context: str                    # parent text sent to the model
    score: float                    # fused (RRF) score
    reranker: float | None          # semantic ranker score, 0..4
    caption: str = ""
    extra: dict = field(default_factory=dict)


def odata_quote(value: str) -> str:
    return value.replace("'", "''")


def security_filter(groups: list[str]) -> str:
    """Documents visible to anyone in `groups`. search.in is fast for large lists;
    the delimiter must not occur in group IDs (GUIDs are safe with ',')."""
    if not groups:
        return "groups/any(g: g eq 'public')"
    joined = ",".join(odata_quote(g) for g in groups + ["public"])
    return f"groups/any(g: search.in(g, '{joined}', ','))"


def build_filter(groups: list[str], doc_ids: list[str] | None = None,
                 sections: list[str] | None = None) -> str:
    parts = [security_filter(groups)]                   # always first, never optional
    if doc_ids:                                         # e.g. "only these handbooks"
        parts.append(f"search.in(doc_id, '{','.join(odata_quote(d) for d in doc_ids)}', ',')")
    if sections:
        parts.append("(" + " or ".join(f"section eq '{odata_quote(s)}'" for s in sections) + ")")
    return " and ".join(parts)


class HybridRetriever:
    def __init__(self, search_client, semantic_config: str = "default", min_reranker: float = 1.5):
        self.c = search_client
        self.semantic_config = semantic_config
        self.min_reranker = min_reranker              # drop weak matches instead of padding the prompt

    def search(self, query: str, groups: list[str], k: int = 5, mode: str = "hybrid-semantic",
               **filters) -> list[Passage]:
        flt = build_filter(groups, **filters)
        vq = [VectorizableTextQuery(text=query, k_nearest_neighbors=50, fields="content_vector")]
        kwargs = dict(filter=flt, top=k * 3,            # over-fetch: several children share a parent
                      select=["id", "doc_id", "version", "title", "section", "source", "content",
                              "parent_content"])
        if mode == "keyword":
            res = self.c.search(search_text=query, **kwargs)
        elif mode == "vector":
            res = self.c.search(search_text=None, vector_queries=vq, **kwargs)
        elif mode == "hybrid":
            res = self.c.search(search_text=query, vector_queries=vq, **kwargs)
        else:                                           # hybrid + semantic ranker (default)
            res = self.c.search(search_text=query, vector_queries=vq,
                                query_type=QueryType.SEMANTIC,
                                semantic_configuration_name=self.semantic_config,
                                query_caption=QueryCaptionType.EXTRACTIVE, **kwargs)
        return self._postprocess(res, k, semantic=(mode == "hybrid-semantic"))

    def _postprocess(self, results, k: int, semantic: bool) -> list[Passage]:
        out: list[Passage] = []
        seen: set[str] = set()
        for r in results:
            rr = r.get("@search.reranker_score")
            if semantic and rr is not None and rr < self.min_reranker:
                continue
            parent_key = f"{r['doc_id']}:{r['version']}:{r['section']}"
            if parent_key in seen:                      # one passage per parent section
                continue
            seen.add(parent_key)
            caps = r.get("@search.captions") or []
            out.append(Passage(
                id=r["id"], parent_key=parent_key, title=r["title"], section=r["section"],
                source=r["source"], content=r["content"], context=r.get("parent_content") or r["content"],
                score=r["@search.score"], reranker=rr,
                caption=(caps[0].text if caps else "")))
            if len(out) == k:
                break
        return out
