"""Project 2 worker: a Container Apps job started by KEDA when research-requests has
messages. Each execution drains a few messages and exits.

Message handling rules:
  success or needs_review  -> complete (the run state holds the outcome)
  transient failure        -> abandon: Service Bus redelivers; checkpoints skip done steps
  permanent failure        -> dead-letter with a reason, after the run is marked failed
After maxDeliveryCount attempts Service Bus dead-letters automatically.
"""
from __future__ import annotations

import asyncio
import logging
import os

from ch11_multiagent.reliability import is_transient

log = logging.getLogger("research.worker")


async def handle(orchestrator, receiver, msg) -> str:
    run_id = str(msg)
    try:
        state = await orchestrator.run(run_id)
    except KeyError:
        receiver.dead_letter_message(msg, reason="unknown-run", error_description=run_id)
        return "dead-lettered"
    except Exception as exc:
        if is_transient(exc):
            receiver.abandon_message(msg)
            return "abandoned"
        receiver.dead_letter_message(msg, reason=type(exc).__name__, error_description=str(exc)[:1000])
        return "dead-lettered"
    receiver.complete_message(msg)
    log.info("run finished", extra={"run_id": run_id, "status": state.status})
    return state.status


async def main(max_messages: int = 5) -> None:  # pragma: no cover - needs Azure
    from agent_framework.foundry import FoundryChatClient
    from azure.cosmos import CosmosClient
    from azure.servicebus import AutoLockRenewer, ServiceBusClient

    from ch09_rag.retrieval import HybridRetriever
    from ch11_multiagent.research.agents import build_agents
    from ch11_multiagent.research.orchestrator import ResearchOrchestrator
    from ch11_multiagent.research.stores import CosmosRunRepo, CosmosStepStore
    from common.clients import credential, search_client
    from common.settings import get_settings

    s, cred = get_settings(), credential()
    deployments = {"planner": s.chat_deployment, "verifier": s.chat_deployment,
                   "researcher": os.getenv("SMALL_DEPLOYMENT", s.chat_deployment), "writer": s.chat_deployment}
    agents = build_agents(lambda role: FoundryChatClient(project_endpoint=s.project_endpoint,
                                                         model=deployments[role], credential=cred))
    db = CosmosClient(s.cosmos_endpoint, credential=cred).get_database_client("research")
    orch = ResearchOrchestrator(agents, HybridRetriever(search_client()),
                                steps=CosmosStepStore(db.get_container_client("runs")),
                                runs=CosmosRunRepo(db.get_container_client("runs")))
    with ServiceBusClient(os.environ["SERVICEBUS_FQDN"], credential=cred) as sb, \
            sb.get_queue_receiver("research-requests", max_wait_time=10) as receiver:
        for msg in receiver.receive_messages(max_message_count=max_messages, max_wait_time=10):
            # Runs can exceed the 5-minute lock; renew it in the background while working.
            with AutoLockRenewer(max_lock_renewal_duration=1800) as renewer:
                renewer.register(receiver, msg)
                print(await handle(orch, receiver, msg))


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main())
