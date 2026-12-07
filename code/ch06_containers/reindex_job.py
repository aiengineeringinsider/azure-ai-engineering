"""Event-driven Container Apps job: drain the re-index queue and run the named
Azure AI Search indexers. One execution handles a batch, then exits; KEDA starts
another execution while messages remain.

Message body: {"indexer": "docs-indexer", "reason": "blob-created"}
"""
import json
import logging
import os
import sys

log = logging.getLogger("reindex_job")


def parse(body: bytes | str) -> str | None:
    """Return the indexer name, or None for a malformed message (dead-letter it)."""
    try:
        data = json.loads(body)
        name = data["indexer"]
    except (ValueError, KeyError, TypeError):
        return None
    return name if isinstance(name, str) and name.replace("-", "").isalnum() else None


def main() -> int:
    from azure.identity import DefaultAzureCredential
    from azure.search.documents.indexes import SearchIndexerClient
    from azure.servicebus import ServiceBusClient

    cred = DefaultAzureCredential(managed_identity_client_id=os.getenv("AZURE_CLIENT_ID"))
    indexers = SearchIndexerClient(os.environ["SEARCH_ENDPOINT"], cred)
    seen: set[str] = set()                         # coalesce duplicates within one batch
    with ServiceBusClient(os.environ["SERVICEBUS_NAMESPACE"], cred) as sb:
        with sb.get_queue_receiver(os.environ["INDEX_QUEUE"], max_wait_time=5) as rx:
            for msg in rx.receive_messages(max_message_count=50):
                name = parse(b"".join(msg.body))
                if name is None:
                    rx.dead_letter_message(msg, reason="malformed", error_description="no indexer")
                    continue
                if name not in seen:
                    indexers.run_indexer(name)      # 409 if already running: let it retry
                    seen.add(name)
                rx.complete_message(msg)
    log.info("ran indexers: %s", sorted(seen))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
