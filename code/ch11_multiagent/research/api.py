"""Project 2 API: submit a research question, poll its status, review flagged runs.

POST /research                 {question}            -> 202 {run_id}
GET  /research/{run_id}                              -> run state (owner only)
POST /research/{run_id}/review {approve, note}       -> completed or rejected (reviewer role)
"""
from __future__ import annotations

import os
import uuid
from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from ch10_agents.agent_app import current_caller
from ch10_agents.policy import Caller
from ch11_multiagent.research.models import RunState

app = FastAPI(title="Project 2: multi-agent research")
REVIEWER_ROLE = "Research.Reviewer"


class Submit(BaseModel):
    question: str = Field(min_length=10, max_length=2000)


class Review(BaseModel):
    approve: bool
    note: str = Field(min_length=3, max_length=2000)


@lru_cache
def backend():
    """(repo, send) in production: Cosmos runs container and a Service Bus sender."""
    from azure.cosmos import CosmosClient
    from azure.servicebus import ServiceBusClient, ServiceBusMessage

    from ch11_multiagent.research.stores import CosmosRunRepo
    from common.clients import credential
    cred = credential()
    repo = CosmosRunRepo(CosmosClient(os.environ["COSMOS_ENDPOINT"], credential=cred)
                         .get_database_client("research").get_container_client("runs"))
    sb = ServiceBusClient(os.environ["SERVICEBUS_FQDN"], credential=cred)

    def send(run_id: str) -> None:
        with sb.get_queue_sender("research-requests") as sender:
            # message_id = run_id: duplicate detection drops a resubmitted message
            sender.send_messages(ServiceBusMessage(run_id, message_id=run_id, content_type="text/plain"))
    return repo, send


def get_backend():
    return backend()


def groups_of(caller: Caller) -> list[str]:
    return sorted(r for r in caller.roles if r.startswith("grp:"))   # demo; use the groups claim (Chapter 9)


@app.post("/research", status_code=202)
def submit(req: Submit, caller: Caller = Depends(current_caller), be=Depends(get_backend)):
    repo, send = be
    run = RunState(run_id=str(uuid.uuid4()), question=req.question, requested_by=caller.oid, groups=groups_of(caller))
    repo.save(run)                     # state first, then the message: the worker always finds the run
    send(run.run_id)
    return {"run_id": run.run_id, "status": run.status}


@app.get("/research/{run_id}", response_model=RunState)
def status(run_id: str, caller: Caller = Depends(current_caller), be=Depends(get_backend)):
    run = be[0].load(run_id)
    if run is None or (run.requested_by != caller.oid and REVIEWER_ROLE not in caller.roles):
        raise HTTPException(404, "run not found")
    return run


@app.post("/research/{run_id}/review", response_model=RunState)
def review(run_id: str, req: Review, caller: Caller = Depends(current_caller), be=Depends(get_backend)):
    if REVIEWER_ROLE not in caller.roles:
        raise HTTPException(403, "reviewer role required")
    repo = be[0]
    run = repo.load(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    if run.status != "needs_review":
        raise HTTPException(409, f"run is {run.status}")
    if run.requested_by == caller.oid:
        raise HTTPException(403, "requesters cannot review their own runs")   # four-eyes rule
    run.status = "completed" if req.approve else "rejected"
    run.review_note = f"{caller.oid}: {req.note}"
    repo.save(run)
    return run
