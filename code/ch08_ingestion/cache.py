"""Section 8.5: response caching (exact) and semantic caching with Azure Managed Redis.

Two layers, checked in order:
  1. exact cache  - same normalized question, same scope -> same answer (cheap hash lookup)
  2. semantic cache - a *similar enough* earlier question in the same scope (vector KNN)
The scope key is part of every lookup: it includes the deployment, the prompt version, and
the caller's permission scope, so one user's cached answer is never served to a user who
may not see the underlying documents.
"""
import hashlib
import json
import re
import struct
import time
from dataclasses import dataclass
from typing import Protocol


def normalize(q: str) -> str:
    return re.sub(r"\s+", " ", q.strip().lower()).rstrip("?!. ")


def scope_key(deployment: str, prompt_version: str, groups: list[str]) -> str:
    """Everything that changes the right answer must be in the scope."""
    acl = ",".join(sorted(set(groups)))
    return hashlib.sha256(f"{deployment}|{prompt_version}|{acl}".encode()).hexdigest()[:16]


@dataclass
class CacheHit:
    answer: dict
    kind: str              # "exact" | "semantic"
    similarity: float = 1.0


class Store(Protocol):
    def get_exact(self, key: str) -> dict | None: ...
    def set_exact(self, key: str, value: dict, ttl: int) -> None: ...
    def knn(self, scope: str, vector: list[float]) -> tuple[dict, float] | None: ...
    def add_vector(self, scope: str, vector: list[float], value: dict, ttl: int) -> None: ...


class SemanticCache:
    def __init__(self, store: Store, embed, threshold: float = 0.95, ttl_s: int = 3600):
        self.store, self.embed, self.threshold, self.ttl = store, embed, threshold, ttl_s

    def _exact_key(self, scope: str, q: str) -> str:
        return f"resp:{scope}:{hashlib.sha256(normalize(q).encode()).hexdigest()}"

    def lookup(self, scope: str, question: str) -> tuple[CacheHit | None, list[float] | None]:
        if (v := self.store.get_exact(self._exact_key(scope, question))) is not None:
            return CacheHit(v, "exact"), None
        vec = self.embed([normalize(question)])[0]
        found = self.store.knn(scope, vec)
        if found and found[1] >= self.threshold:
            return CacheHit(found[0], "semantic", found[1]), vec
        return None, vec                           # reuse the vector when storing

    def store_answer(self, scope: str, question: str, answer: dict, vector: list[float] | None) -> None:
        if answer.get("cacheable") is False:       # e.g. personal data, low confidence, tool side effects
            return
        self.store.set_exact(self._exact_key(scope, question), answer, self.ttl)
        if vector is not None:
            self.store.add_vector(scope, vector, answer, self.ttl)


# ------------------------------------------------------------------ in-memory store (tests, local dev)
class MemoryStore:
    def __init__(self):
        self.kv: dict[str, tuple[float, dict]] = {}
        self.vecs: list[tuple[str, list[float], dict, float]] = []

    def get_exact(self, key):
        item = self.kv.get(key)
        return item[1] if item and item[0] > time.time() else None

    def set_exact(self, key, value, ttl):
        self.kv[key] = (time.time() + ttl, value)

    def knn(self, scope, vector):
        def cos(a, b):
            dot = sum(x * y for x, y in zip(a, b))
            na = sum(x * x for x in a) ** 0.5
            nb = sum(y * y for y in b) ** 0.5
            return dot / (na * nb or 1)
        live = [(cos(vector, v), val) for s, v, val, exp in self.vecs if s == scope and exp > time.time()]
        if not live:
            return None
        sim, val = max(live, key=lambda t: t[0])
        return val, sim

    def add_vector(self, scope, vector, value, ttl):
        self.vecs.append((scope, vector, value, time.time() + ttl))


# ------------------------------------------------------------------ Azure Managed Redis store
class RedisStore:
    """Requires the RediSearch module (chosen at creation; Enterprise clustering policy and
    NoEviction). Because nothing is evicted, every key carries a TTL."""

    INDEX = "idx:semcache"

    def __init__(self, client, dims: int):
        self.r, self.dims = client, dims
        self._ensure_index()

    @classmethod
    def from_settings(cls, host: str, dims: int) -> "RedisStore":
        import redis
        from redis_entraid.cred_provider import create_from_default_azure_credential

        provider = create_from_default_azure_credential(("https://redis.azure.com/.default",))
        client = redis.Redis(host=host, port=10000, ssl=True, credential_provider=provider)
        return cls(client, dims)

    def _ensure_index(self):
        from redis.commands.search.field import TagField, TextField, VectorField
        from redis.commands.search.index_definition import IndexDefinition, IndexType

        try:
            self.r.ft(self.INDEX).info()
        except Exception:                          # noqa: BLE001 - index does not exist yet
            self.r.ft(self.INDEX).create_index(
                [TagField("scope"), TextField("answer"),
                 VectorField("vec", "HNSW", {"TYPE": "FLOAT32", "DIM": self.dims,
                                             "DISTANCE_METRIC": "COSINE"})],
                definition=IndexDefinition(prefix=["sem:"], index_type=IndexType.HASH))

    def get_exact(self, key):
        raw = self.r.get(key)
        return json.loads(raw) if raw else None

    def set_exact(self, key, value, ttl):
        self.r.set(key, json.dumps(value), ex=ttl)

    def knn(self, scope, vector):
        from redis.commands.search.query import Query

        q = (Query(f"(@scope:{{{scope}}})=>[KNN 1 @vec $v AS dist]")
             .return_fields("answer", "dist").dialect(2))
        res = self.r.ft(self.INDEX).search(q, query_params={"v": _f32(vector)})
        if not res.docs:
            return None
        doc = res.docs[0]
        return json.loads(doc.answer), 1 - float(doc.dist)      # cosine distance -> similarity

    def add_vector(self, scope, vector, value, ttl):
        key = f"sem:{scope}:{hashlib.sha256(_f32(vector)).hexdigest()[:24]}"
        self.r.hset(key, mapping={"scope": scope, "answer": json.dumps(value), "vec": _f32(vector)})
        self.r.expire(key, ttl)


def _f32(v: list[float]) -> bytes:
    return struct.pack(f"<{len(v)}f", *v)
