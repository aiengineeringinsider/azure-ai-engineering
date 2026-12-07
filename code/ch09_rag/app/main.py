"""Project 1: enterprise RAG chatbot API.

POST /chat  {question, conversation_id?}  -> answer, citations, usage, trace id
Pipeline: identity -> (rewrite follow-up) -> cache -> hybrid+semantic retrieval with security
trimming -> grounded prompt -> Responses API -> citation validation -> history -> telemetry.
"""
import base64
import json
import logging
import os
import time
import uuid
from functools import lru_cache

from fastapi import Depends, FastAPI, Header, HTTPException
from opentelemetry import trace
from pydantic import BaseModel, Field

from ch08_ingestion.cache import MemoryStore, SemanticCache, scope_key
from ch09_rag.prompting import PROMPT_VERSION, build_prompt, extract_citations, rewrite_followup
from ch09_rag.retrieval import HybridRetriever
from common.settings import Settings, get_settings

if os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
    from azure.monitor.opentelemetry import configure_azure_monitor
    configure_azure_monitor()                       # traces, logs, metrics to Application Insights

log = logging.getLogger("rag")
tracer = trace.get_tracer("project1.rag")
app = FastAPI(title="Project 1: enterprise RAG chatbot")


# ------------------------------------------------------------------ identity
class User(BaseModel):
    oid: str
    name: str = ""
    groups: list[str] = []


def current_user(x_ms_client_principal: str | None = Header(default=None)) -> User:
    """Container Apps built-in auth (Easy Auth) validates the Entra token and forwards the
    claims in X-MS-CLIENT-PRINCIPAL. Without it, refuse: never default to 'anonymous'."""
    if not x_ms_client_principal:
        raise HTTPException(401, "authentication required")
    claims = json.loads(base64.b64decode(x_ms_client_principal))
    values = {}
    for c in claims.get("claims", []):
        values.setdefault(c["typ"], []).append(c["val"])
    oid = (values.get("http://schemas.microsoft.com/identity/claims/objectidentifier") or values.get("oid") or [""])[0]
    if not oid:
        raise HTTPException(401, "no object id in token")
    # More than ~200 groups -> token carries an overage claim; resolve via Graph (not shown).
    return User(oid=oid, name=(values.get("name") or [""])[0], groups=values.get("groups", []))


# ------------------------------------------------------------------ dependencies
@lru_cache
def retriever() -> HybridRetriever:
    from common.clients import search_client
    return HybridRetriever(search_client())


@lru_cache
def llm():
    from common.clients import openai_client
    return openai_client()


@lru_cache
def cache() -> SemanticCache:
    s = get_settings()

    def embed(texts):
        out = llm().embeddings.create(model=s.embed_deployment, input=texts, dimensions=s.embed_dimensions)
        return [d.embedding for d in out.data]
    if s.redis_host:
        from ch08_ingestion.cache import RedisStore
        return SemanticCache(RedisStore.from_settings(s.redis_host, s.embed_dimensions), embed)
    return SemanticCache(MemoryStore(), embed)


class History:
    """Conversation turns; Cosmos DB in production (partition key /userId), memory locally."""
    def __init__(self):
        self._mem: dict[str, list[tuple[str, str]]] = {}

    def get(self, user: str, conv: str) -> list[tuple[str, str]]:
        return self._mem.get(f"{user}:{conv}", [])

    def add(self, user: str, conv: str, q: str, a: str) -> None:
        self._mem.setdefault(f"{user}:{conv}", []).extend([("user", q), ("assistant", a)])


class CosmosHistory(History):
    """One item per conversation, partitioned by user; TTL on the container expires old chats."""
    def __init__(self, endpoint: str):
        from azure.cosmos import CosmosClient

        from common.clients import credential
        self.c = CosmosClient(endpoint, credential()).get_database_client("rag") \
            .get_container_client("conversations")

    def get(self, user, conv):
        from azure.cosmos.exceptions import CosmosResourceNotFoundError
        try:
            return [tuple(t) for t in self.c.read_item(conv, partition_key=user)["turns"]]
        except CosmosResourceNotFoundError:
            return []

    def add(self, user, conv, q, a):
        turns = self.get(user, conv) + [("user", q), ("assistant", a)]
        self.c.upsert_item({"id": conv, "userId": user, "turns": turns[-20:]})


@lru_cache
def history() -> History:
    s = get_settings()
    return CosmosHistory(s.cosmos_endpoint) if s.cosmos_endpoint else History()


# ------------------------------------------------------------------ API
class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    conversation_id: str | None = None


class CitationOut(BaseModel):
    n: int
    title: str
    section: str
    source: str


class ChatResponse(BaseModel):
    answer: str
    citations: list[CitationOut]
    conversation_id: str
    cached: str | None = None
    grounded: bool
    usage: dict
    latency_ms: int
    trace_id: str


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, user: User = Depends(current_user), s: Settings = Depends(get_settings),
         r: HybridRetriever = Depends(retriever), client=Depends(llm),
         c: SemanticCache = Depends(cache), h: History = Depends(history)) -> ChatResponse:
    t0 = time.perf_counter()
    conv = req.conversation_id or str(uuid.uuid4())
    with tracer.start_as_current_span("rag.chat") as span:
        trace_id = format(span.get_span_context().trace_id, "032x")
        span.set_attributes({"rag.prompt_version": PROMPT_VERSION, "rag.deployment": s.chat_deployment,
                             "enduser.id": user.oid, "rag.groups": len(user.groups)})
        turns = h.get(user.oid, conv)
        query = rewrite_followup(client, s.chat_deployment, req.question, turns)

        scope = scope_key(s.chat_deployment, PROMPT_VERSION, user.groups)
        hit, vec = (None, None) if turns else c.lookup(scope, query)   # no cache for follow-ups
        if hit:
            span.set_attribute("rag.cache", hit.kind)
            return ChatResponse(**hit.answer, conversation_id=conv, cached=hit.kind,
                                latency_ms=int((time.perf_counter() - t0) * 1000), trace_id=trace_id)

        with tracer.start_as_current_span("rag.retrieve") as rs:
            passages = r.search(query, user.groups, k=5)
            rs.set_attributes({"rag.passages": len(passages),
                               "rag.top_reranker": passages[0].reranker or 0 if passages else 0})
        if not passages:
            answer, cites, usage, grounded = ("I can't find this in the documents I can access. "
                                              "Try rephrasing, or ask the policy owner."), [], {}, False
        else:
            p = build_prompt(query, passages, history=turns)
            with tracer.start_as_current_span("rag.generate") as gs:
                resp = client.responses.create(model=s.chat_deployment, instructions=p.instructions,
                                               input=p.input, max_output_tokens=700)
                gs.set_attributes({"gen_ai.usage.input_tokens": resp.usage.input_tokens,
                                   "gen_ai.usage.output_tokens": resp.usage.output_tokens})
            answer, cites, invalid = extract_citations(resp.output_text, p.used)
            grounded = bool(cites)
            if invalid:
                log.warning("model cited non-existent sources %s", invalid)
            usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        body = {"answer": answer, "citations": [ci.__dict__ for ci in cites], "grounded": grounded,
                "usage": usage, "cacheable": grounded}
        if not turns:
            c.store_answer(scope, query, body, vec)
        h.add(user.oid, conv, req.question, answer)
        body.pop("cacheable")
        span.set_attribute("rag.grounded", grounded)
        return ChatResponse(**body, conversation_id=conv, latency_ms=int((time.perf_counter() - t0) * 1000),
                            trace_id=trace_id)
