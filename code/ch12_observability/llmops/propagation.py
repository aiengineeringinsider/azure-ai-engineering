"""Section 12.4: keep one trace across HTTP, queues, and workers.

HTTP calls carry W3C `traceparent` and `baggage` headers automatically once the
HTTP client is instrumented. A Service Bus message does not: the producer must
write the context into the message's application properties and the consumer must
read it back before it starts work. Without this, a queued multi-agent run appears
as two unrelated traces."""
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from fastapi import Request
from opentelemetry import context, propagate, trace
from starlette.middleware.base import BaseHTTPMiddleware

from ch12_observability.llmops.telemetry import REQUEST_ID, request_context

tracer = trace.get_tracer("ch12.propagation")


def inject_into(properties: dict) -> dict:
    """Write traceparent, tracestate, and baggage into message properties."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    properties.update(carrier)
    return properties


@contextmanager
def continue_trace(properties: Mapping, span_name: str) -> Iterator[trace.Span]:
    """Consumer side: restore the producer's context and open a CONSUMER span under it."""
    carrier = {str(k): (v.decode() if isinstance(v, bytes) else str(v)) for k, v in (properties or {}).items()}
    token = context.attach(propagate.extract(carrier))
    try:
        with tracer.start_as_current_span(span_name, kind=trace.SpanKind.CONSUMER) as span:
            yield span
    finally:
        context.detach(token)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Accept the caller's x-request-id (or create one), put it in baggage for the
    whole request, and return it so a support ticket can quote it."""

    async def dispatch(self, request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if incoming.isalnum() and len(incoming) <= 64 else None
        tenant = request.headers.get("x-tenant", "")
        with request_context(rid, tenant=tenant) as request_id:
            trace.get_current_span().set_attribute(REQUEST_ID, request_id)
            response = await call_next(request)
        response.headers["x-request-id"] = request_id
        return response
