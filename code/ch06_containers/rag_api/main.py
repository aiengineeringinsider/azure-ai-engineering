"""Chapter 6: the RAG API that we containerize and deploy to Container Apps and AKS.

Retrieval: hybrid (BM25 + vector) query against Azure AI Search.
Generation: Azure OpenAI v1 Responses API, grounded on the retrieved chunks.
Identity: DefaultAzureCredential -> managed identity (Container Apps) or
workload identity (AKS). No keys.
"""
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Protocol

from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from common.settings import Settings, get_settings

log = logging.getLogger("rag_api")
APP_VERSION = os.getenv("APP_VERSION", "dev")       # set from the image tag at build time


class Retriever(Protocol):
    def search(self, question: str, k: int) -> list[dict]: ...


class Generator(Protocol):
    def answer(self, question: str, context: list[dict]) -> tuple[str, int, int]: ...


class AzureSearchRetriever:
    """Hybrid retrieval: keyword + vector in one request, fused with RRF by the service."""

    def __init__(self, s: Settings):
        from azure.search.documents.models import VectorizedQuery

        from common.clients import openai_client, search_client

        self._s, self._search, self._oai, self._VQ = s, search_client(), openai_client(), VectorizedQuery

    def search(self, question: str, k: int) -> list[dict]:
        emb = self._oai.embeddings.create(model=self._s.embed_deployment, input=question,
                                          dimensions=self._s.embed_dimensions).data[0].embedding
        results = self._search.search(
            search_text=question,
            vector_queries=[self._VQ(vector=emb, k_nearest_neighbors=50, fields="content_vector")],
            select=["id", "title", "content", "source"],
            top=k,
        )
        return [{"id": r["id"], "title": r["title"], "content": r["content"],
                 "source": r["source"], "score": r["@search.score"]} for r in results]


class AzureOpenAIGenerator:
    SYSTEM = ("Answer only from the numbered sources. Cite sources as [n]. "
              "If the sources do not contain the answer, say you do not know.")

    def __init__(self, s: Settings):
        from common.clients import openai_client

        self._s, self._oai = s, openai_client()

    def answer(self, question: str, context: list[dict]) -> tuple[str, int, int]:
        sources = "\n\n".join(f"[{i}] {c['title']}\n{c['content']}" for i, c in enumerate(context, 1))
        resp = self._oai.responses.create(
            model=self._s.chat_deployment, instructions=self.SYSTEM,
            input=f"Sources:\n{sources}\n\nQuestion: {question}", max_output_tokens=600)
        return resp.output_text, resp.usage.input_tokens, resp.usage.output_tokens


_state: dict = {"ready": False}


def get_retriever() -> Retriever:
    return AzureSearchRetriever(get_settings())


def get_generator() -> Generator:
    return AzureOpenAIGenerator(get_settings())


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Readiness flips to true only after the identity can obtain a token. A replica
    # that cannot authenticate never receives traffic, and the revision fails to activate.
    if os.getenv("SKIP_WARMUP") != "1":
        from common.clients import AI_SCOPE, credential
        credential().get_token(AI_SCOPE)
    _state["ready"] = True
    yield
    _state["ready"] = False                         # SIGTERM: stop taking new traffic first


app = FastAPI(title="RAG API", version=APP_VERSION, lifespan=lifespan)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class Citation(BaseModel):
    n: int
    title: str
    source: str


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
    input_tokens: int
    output_tokens: int
    latency_ms: int
    version: str


@app.get("/healthz")
def healthz() -> dict:
    """Liveness: the process answers. Never calls dependencies (a dependency outage
    must not make the platform restart every replica)."""
    return {"status": "ok"}


@app.get("/readyz")
def readyz(response: Response) -> dict:
    """Readiness: start-up finished and the identity works."""
    if not _state["ready"]:
        response.status_code = 503
        return {"status": "starting"}
    return {"status": "ready", "version": APP_VERSION}


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, response: Response,
        retriever: Retriever = Depends(get_retriever),
        generator: Generator = Depends(get_generator)):
    t0 = time.perf_counter()
    try:
        chunks = retriever.search(req.question, req.top_k)
    except Exception as exc:                        # noqa: BLE001 - surface as 502, log detail
        log.exception("retrieval failed")
        raise HTTPException(502, "retrieval unavailable") from exc
    if not chunks:
        answer, tin, tout = "I could not find this in the indexed documents.", 0, 0
    else:
        answer, tin, tout = generator.answer(req.question, chunks)
    response.headers["x-app-version"] = APP_VERSION  # shows which revision served the call
    return AskResponse(
        answer=answer,
        citations=[Citation(n=i, title=c["title"], source=c["source"]) for i, c in enumerate(chunks, 1)],
        input_tokens=tin, output_tokens=tout,
        latency_ms=int((time.perf_counter() - t0) * 1000), version=APP_VERSION)
