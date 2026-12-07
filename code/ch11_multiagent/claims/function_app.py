"""Project 3 on Azure Functions (Python v2 model, Flex Consumption).

Service Bus triggers use identity-based connections:
  ServiceBusConnection__fullyQualifiedNamespace=<ns>.servicebus.windows.net
The HTTP review endpoint sits behind App Service Authentication (Entra ID), which
forwards the validated user in X-MS-CLIENT-PRINCIPAL.
"""
from __future__ import annotations

import base64
import json
import logging
import os
from functools import lru_cache

import azure.functions as func

from ch11_multiagent.claims import workflow as wf

app = func.FunctionApp()
MAX_DELIVERY = 5        # must match the queues' maxDeliveryCount


@lru_cache
def deps() -> wf.Deps:  # pragma: no cover - production wiring
    from azure.cosmos import CosmosClient
    from azure.servicebus import ServiceBusClient, ServiceBusMessage

    from ch07_foundry.docintel import pdf_to_markdown
    from ch11_multiagent.claims.extraction import extract_fields, summarize_for_adjuster
    from ch11_multiagent.claims.scoring import AzureMLScorer
    from ch11_multiagent.claims.stores import CosmosClaimRepo, policy_lookup
    from common.clients import credential, openai_client
    from common.settings import get_settings

    s, cred = get_settings(), credential()
    sb = ServiceBusClient(os.environ["ServiceBusConnection__fullyQualifiedNamespace"], credential=cred)

    class Bus:
        def send(self, queue: str, claim_id: str) -> None:
            with sb.get_queue_sender(queue) as sender:
                # message_id makes a duplicate send of the same stage transition a no-op
                sender.send_messages(ServiceBusMessage(claim_id, message_id=f"{claim_id}:{queue}"))

    db = CosmosClient(s.cosmos_endpoint, credential=cred).get_database_client("claims")
    scorer = AzureMLScorer(os.environ["RISK_SCORING_URI"], cred)
    return wf.Deps(
        repo=CosmosClaimRepo(db.get_container_client("claims")), bus=Bus(),
        read_document=lambda url: pdf_to_markdown(url)[0],
        extract=lambda md: extract_fields(openai_client(), s.chat_deployment, md),
        policies=policy_lookup(db.get_container_client("policies")),
        score=scorer.score,
        summarize=lambda st: summarize_for_adjuster(openai_client(), s.chat_deployment, st),
        pay=lambda key, amount: f"PAY-{key[:8]}",      # call the payment API with Idempotency-Key: key
        require_human_for_all=os.getenv("REQUIRE_HUMAN_FOR_ALL", "false") == "true")


def _run(stage: str, msg: func.ServiceBusMessage, handler, **kw) -> None:
    claim_id = msg.get_body().decode()
    result = handler(deps(), claim_id, **kw)
    logging.info("claims %s %s -> %s (delivery %s)", stage, claim_id, result, msg.delivery_count)


@app.service_bus_queue_trigger(arg_name="msg", queue_name="claims-intake", connection="ServiceBusConnection")
def intake(msg: func.ServiceBusMessage) -> None:
    ev = json.loads(msg.get_body().decode())
    ev = ev[0] if isinstance(ev, list) else ev                 # Event Grid schema
    claim_id = wf.on_intake(deps(), ev["data"]["url"], ev["data"].get("eTag", "").strip('"'))
    logging.info("claims intake %s -> %s", ev["data"]["url"], claim_id)


@app.service_bus_queue_trigger(arg_name="msg", queue_name="claims-extract", connection="ServiceBusConnection")
def extract(msg: func.ServiceBusMessage) -> None:
    _run("extract", msg, wf.on_extract)


@app.service_bus_queue_trigger(arg_name="msg", queue_name="claims-score", connection="ServiceBusConnection")
def score(msg: func.ServiceBusMessage) -> None:
    _run("score", msg, wf.on_score, last_attempt=(msg.delivery_count or 1) >= MAX_DELIVERY)


@app.service_bus_queue_trigger(arg_name="msg", queue_name="claims-decide", connection="ServiceBusConnection")
def decide(msg: func.ServiceBusMessage) -> None:
    _run("decide", msg, wf.on_decide)


@app.service_bus_queue_trigger(arg_name="msg", queue_name="claims-pay", connection="ServiceBusConnection")
def pay(msg: func.ServiceBusMessage) -> None:
    _run("pay", msg, wf.on_pay)


def principal(req: func.HttpRequest) -> tuple[str, set[str]]:
    raw = req.headers.get("x-ms-client-principal")
    if not raw:
        raise PermissionError("authentication required")
    p = json.loads(base64.b64decode(raw))
    claims = p.get("claims", [])
    oid = next((c["val"] for c in claims if c["typ"].endswith("objectidentifier") or c["typ"] == "oid"), "")
    return oid, {c["val"] for c in claims if c["typ"] in ("roles", p.get("role_typ", "roles"))}


@app.route(route="claims/{claim_id}/review", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def review(req: func.HttpRequest) -> func.HttpResponse:
    """Anonymous at the Functions level because platform authentication already
    rejected unauthenticated callers; authorization happens below."""
    try:
        oid, roles = principal(req)
        body = req.get_json()
        state = wf.on_review(deps(), req.route_params["claim_id"], approver=oid, roles=roles,
                             approve=bool(body["approve"]), note=str(body.get("note", ""))[:2000],
                             payout=body.get("payout"))
        return func.HttpResponse(state.model_dump_json(include={"claim_id", "stage", "decision"}),
                                 mimetype="application/json")
    except PermissionError as e:
        return func.HttpResponse(str(e), status_code=403)
    except wf.StageConflict:
        return func.HttpResponse("claim is not awaiting approval", status_code=409)
    except (KeyError, ValueError) as e:
        return func.HttpResponse(f"bad request: {e}", status_code=400)


@app.route(route="claims/{claim_id}/status", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def status(req: func.HttpRequest) -> func.HttpResponse:
    """Minimal status for integrations such as the n8n workflow (Section 11.5). The
    caller is an application with the Claims.StatusReader app role; no PII is returned."""
    try:
        _, roles = principal(req)
    except PermissionError as e:
        return func.HttpResponse(str(e), status_code=401)
    if not roles & {"Claims.StatusReader", "Claims.Approver"}:
        return func.HttpResponse("Claims.StatusReader role required", status_code=403)
    s = deps().repo.load(req.route_params["claim_id"])
    if s is None:
        return func.HttpResponse("not found", status_code=404)
    body = {"claim_id": s.claim_id, "stage": s.stage, "updated_at": s.updated_at,
            "outcome": s.decision.outcome if s.decision else None}
    return func.HttpResponse(json.dumps(body), mimetype="application/json")
