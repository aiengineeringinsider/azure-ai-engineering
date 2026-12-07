"""Lab 8: Azure Functions (Python v2 model, Flex Consumption) that ingests documents.

Event flow: Blob upload -> Event Grid system topic -> Service Bus queue `ingest`
            -> this function -> Document Intelligence -> chunk -> embed -> AI Search.
The Service Bus connection is identity-based: app setting
ServiceBusConnection__fullyQualifiedNamespace=<ns>.servicebus.windows.net (no connection string).
"""
import json
import logging

import azure.functions as func

from ch08_ingestion.pipeline import BlobEvent, handle

app = func.FunctionApp()


def parse_event(body: str) -> BlobEvent:
    """Accept Event Grid schema (array or single event) and CloudEvents schema."""
    ev = json.loads(body)
    ev = ev[0] if isinstance(ev, list) else ev
    data = ev["data"]
    return BlobEvent(
        url=data["url"],
        etag=data.get("eTag", data.get("etag", "")).strip('"'),
        event_type=ev.get("eventType") or ev.get("type", ""),
        content_type=data.get("contentType", "application/octet-stream"),
    )


@app.function_name("ingest_document")
@app.service_bus_queue_trigger(arg_name="msg", queue_name="ingest", connection="ServiceBusConnection")
def ingest_document(msg: func.ServiceBusMessage) -> None:
    from ch08_ingestion.azure_adapters import embed_texts, extract_markdown, search_index

    ev = parse_event(msg.get_body().decode())
    logging.info("ingest %s (%s), delivery %s", ev.title, ev.event_type, msg.delivery_count)
    # Any exception abandons the message; Service Bus redelivers it, and after
    # maxDeliveryCount (5) moves it to the dead-letter queue for inspection.
    result = handle(ev, extract_markdown, embed_texts, search_index())
    logging.info("result %s", result)
