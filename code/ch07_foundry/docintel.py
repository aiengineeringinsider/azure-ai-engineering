"""Section 7.8: Document Intelligence layout to Markdown, the usual first step of RAG ingestion.

Run:  python -m ch07_foundry.docintel https://<account>.blob.core.windows.net/docs/policy.pdf
"""
import sys

from common.clients import credential
from common.settings import get_settings


def pdf_to_markdown(url: str) -> tuple[str, int]:
    from azure.ai.documentintelligence import DocumentIntelligenceClient
    from azure.ai.documentintelligence.models import AnalyzeDocumentRequest, DocumentContentFormat

    client = DocumentIntelligenceClient(get_settings().services_endpoint, credential())
    poller = client.begin_analyze_document(
        "prebuilt-layout",                         # tables, headings, reading order
        AnalyzeDocumentRequest(url_source=url),    # the service reads the blob: grant it access, or send bytes
        output_content_format=DocumentContentFormat.MARKDOWN,
    )
    result = poller.result()
    return result.content, len(result.pages)


if __name__ == "__main__":
    md, pages = pdf_to_markdown(sys.argv[1])
    print(f"{pages} pages, {len(md)} characters of Markdown\n")
    print(md[:1500])
