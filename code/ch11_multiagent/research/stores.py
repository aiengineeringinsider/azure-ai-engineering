"""Cosmos DB persistence for runs and step checkpoints (container `runs`, partition
key /run_id). Optimistic concurrency on the run document prevents two workers that
received the same message from overwriting each other's progress."""
from __future__ import annotations

from azure.core import MatchConditions

from ch11_multiagent.research.models import RunState


class CosmosRunRepo:
    def __init__(self, container) -> None:
        self.c = container
        self._etags: dict[str, str] = {}

    def load(self, run_id):
        from azure.cosmos.exceptions import CosmosResourceNotFoundError
        try:
            doc = self.c.read_item(run_id, partition_key=run_id)
        except CosmosResourceNotFoundError:
            return None
        self._etags[run_id] = doc["_etag"]
        return RunState.model_validate(doc)

    def save(self, state: RunState) -> None:
        body = {"id": state.run_id, "type": "run", **state.model_dump()}
        etag = self._etags.get(state.run_id)
        if etag:   # fails with 412 if another worker saved since we read: let the message retry
            res = self.c.replace_item(state.run_id, body, etag=etag, match_condition=MatchConditions.IfNotModified)
        else:
            res = self.c.create_item(body)
        self._etags[state.run_id] = res["_etag"]


class CosmosStepStore:
    def __init__(self, container) -> None:
        self.c = container

    def get(self, key):
        from azure.cosmos.exceptions import CosmosResourceNotFoundError
        run_id = key.split(":", 1)[0]
        try:
            return self.c.read_item(_doc_id(key), partition_key=run_id)["value"]
        except CosmosResourceNotFoundError:
            return None

    def put(self, key, value):
        self.c.upsert_item({"id": _doc_id(key), "run_id": key.split(":", 1)[0], "type": "step", "value": value})


def _doc_id(key: str) -> str:
    return key.replace(":", "_").replace("/", "_")      # Cosmos ids cannot contain '/'
