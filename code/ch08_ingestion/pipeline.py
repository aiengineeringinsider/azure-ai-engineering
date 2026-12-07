"""Section 8.3: the ingestion pipeline: extract -> chunk -> embed -> index.

Pure orchestration with injected dependencies, so the same code runs in an Azure
Function, a Container Apps job, or a test. Properties that make it safe to retry:
  * deterministic chunk IDs (same document version -> same keys -> upsert, no duplicates)
  * the document version (blob ETag) is stored with every chunk, and chunks of older
    versions are deleted after the new ones are indexed
  * embedding in batches with a bounded size; a failure raises, the message is retried
"""
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ch08_ingestion.chunking import Chunk, hierarchical_split, stable_id

log = logging.getLogger("ingest")

Extractor = Callable[[str], str]                       # blob URL -> Markdown
Embedder = Callable[[list[str]], list[list[float]]]   # texts -> vectors


class Index:                                           # what the pipeline needs from AI Search
    def upsert(self, docs: list[dict]) -> None: ...
    def ids_for_document(self, doc_id: str) -> list[tuple[str, str]]: ...   # (id, version)
    def delete(self, ids: list[str]) -> None: ...


@dataclass
class BlobEvent:
    url: str
    etag: str
    event_type: str                                    # Microsoft.Storage.BlobCreated / BlobDeleted
    content_type: str = "application/pdf"
    acl_groups: tuple[str, ...] = ()                   # security trimming, Chapter 9

    @property
    def doc_id(self) -> str:
        return stable_id(self.url)

    @property
    def title(self) -> str:
        return self.url.rsplit("/", 1)[-1]


SUPPORTED = {"application/pdf", "text/markdown", "text/plain",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def batched(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def to_index_docs(ev: BlobEvent, parents: list[Chunk], children: list[Chunk],
                  vectors: list[list[float]]) -> list[dict]:
    parent_text = {p.metadata["id"]: p.text for p in parents}
    return [{
        "id": stable_id(ev.doc_id, ev.etag, c.index),
        "doc_id": ev.doc_id,
        "version": ev.etag,
        "title": ev.title,
        "source": ev.url,
        "section": c.section,
        "content": c.text,                              # what is matched (small, precise)
        "parent_content": parent_text[c.parent_id],     # what the model reads (larger context)
        "content_vector": v,
        "chunk_index": c.index,
        "groups": list(ev.acl_groups),
    } for c, v in zip(children, vectors, strict=True)]


def handle(ev: BlobEvent, extract: Extractor, embed: Embedder, index: Index,
           embed_batch: int = 64) -> dict:
    if ev.event_type.endswith("BlobDeleted"):
        stale = [i for i, _ in index.ids_for_document(ev.doc_id)]
        index.delete(stale)
        return {"action": "deleted", "chunks": len(stale)}
    if ev.content_type not in SUPPORTED:
        return {"action": "skipped", "reason": f"unsupported {ev.content_type}"}

    markdown = extract(ev.url)
    if not markdown.strip():
        return {"action": "skipped", "reason": "no text (scanned image without OCR?)"}
    parents, children = hierarchical_split(markdown, ev.doc_id)

    vectors: list[list[float]] = []
    for batch in batched([c.text for c in children], embed_batch):
        vectors.extend(embed(batch))
    docs = to_index_docs(ev, parents, children, vectors)
    for batch in batched(docs, 500):                   # stay under the 1,000-action batch limit
        index.upsert(batch)

    # Delete chunks from previous versions only after the new version is searchable.
    stale = [i for i, ver in index.ids_for_document(ev.doc_id) if ver != ev.etag]
    if stale:
        index.delete(stale)
    log.info("indexed %s: %d chunks, %d stale removed", ev.title, len(docs), len(stale))
    return {"action": "indexed", "chunks": len(docs), "stale_removed": len(stale)}
