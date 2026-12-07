"""Cosmos DB stores for Project 3: claims (partition /claim_id, optimistic concurrency)
and a read-only policies container (partition /number) standing in for the policy
administration system."""
from __future__ import annotations

from azure.core import MatchConditions

from ch11_multiagent.claims.models import ClaimState, Policy


class CosmosClaimRepo:
    def __init__(self, container) -> None:
        self.c, self._etags = container, {}

    def load(self, claim_id):
        from azure.cosmos.exceptions import CosmosResourceNotFoundError
        try:
            doc = self.c.read_item(claim_id, partition_key=claim_id)
        except CosmosResourceNotFoundError:
            return None
        self._etags[claim_id] = doc["_etag"]
        return ClaimState.model_validate(doc)

    def save(self, state: ClaimState) -> None:
        body = {"id": state.claim_id, **state.model_dump()}
        etag = self._etags.get(state.claim_id)
        res = (self.c.replace_item(state.claim_id, body, etag=etag, match_condition=MatchConditions.IfNotModified)
               if etag else self.c.create_item(body))
        self._etags[state.claim_id] = res["_etag"]


def policy_lookup(container):
    def get(number: str) -> Policy | None:
        from azure.cosmos.exceptions import CosmosResourceNotFoundError
        try:
            return Policy.model_validate(container.read_item(number, partition_key=number))
        except CosmosResourceNotFoundError:
            return None
    return get
