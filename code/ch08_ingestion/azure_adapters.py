"""Azure implementations of the pipeline's dependencies (keyless)."""
import io
from functools import lru_cache

from azure.search.documents import SearchClient

from common.clients import credential, openai_client
from common.settings import get_settings


def extract_markdown(url: str) -> str:
    """Document Intelligence layout -> Markdown. The function's identity reads the blob
    and sends bytes, so the blob never needs a SAS URL or public access."""
    from azure.ai.documentintelligence import DocumentIntelligenceClient
    from azure.ai.documentintelligence.models import DocumentContentFormat
    from azure.storage.blob import BlobClient

    data = BlobClient.from_blob_url(url, credential=credential()).download_blob().readall()
    di = DocumentIntelligenceClient(get_settings().services_endpoint, credential())
    poller = di.begin_analyze_document("prebuilt-layout", body=io.BytesIO(data),
                                       content_type="application/octet-stream",
                                       output_content_format=DocumentContentFormat.MARKDOWN)
    return poller.result().content


def embed_texts(texts: list[str]) -> list[list[float]]:
    s = get_settings()
    out = openai_client().embeddings.create(model=s.embed_deployment, input=texts,
                                            dimensions=s.embed_dimensions)
    return [d.embedding for d in sorted(out.data, key=lambda d: d.index)]


class SearchIndex:
    def __init__(self, client: SearchClient):
        self.c = client

    def upsert(self, docs: list[dict]) -> None:
        results = self.c.merge_or_upload_documents(docs)
        failed = [r.key for r in results if not r.succeeded]
        if failed:                                   # partial failure: raise so the message is retried
            raise RuntimeError(f"{len(failed)} chunks failed to index, e.g. {failed[:3]}")

    def ids_for_document(self, doc_id: str) -> list[tuple[str, str]]:
        hits = self.c.search(search_text="*", filter=f"doc_id eq '{doc_id}'",
                             select=["id", "version"], top=1000)
        return [(h["id"], h["version"]) for h in hits]

    def delete(self, ids: list[str]) -> None:
        if ids:
            self.c.delete_documents([{"id": i} for i in ids])


@lru_cache
def search_index() -> SearchIndex:
    s = get_settings()
    return SearchIndex(SearchClient(s.search_endpoint, s.search_index, credential()))
