"""Sections 12.3 and 12.4: one telemetry setup for every service in the platform.

- Exports traces, metrics, and logs to Application Insights (Azure Monitor OpenTelemetry).
- Turns on Agent Framework's GenAI instrumentation (OpenTelemetry GenAI semantic conventions:
  invoke_agent, chat, execute_tool spans with gen_ai.* attributes) without prompt content.
- Stamps every span with the business request ID, tenant, pseudonymous user, and prompt
  version from OpenTelemetry baggage, so one KQL filter finds a whole multi-agent request.
- Records cost per model call as a metric, from the token counts on GenAI spans.
"""
import hashlib
import hmac
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import baggage, context, metrics, trace
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor

from ch12_observability.llmops.pricing import PriceTable

# Business context carried in baggage and copied to span attributes.
REQUEST_ID = "app.request_id"
TENANT = "app.tenant"
USER = "enduser.pseudo.id"
PROMPT_VERSION = "app.prompt.version"
AGENT = "app.agent.name"
REVISION = "app.revision"
MODEL_CALL_OPERATIONS = {"chat", "text_completion", "generate_content"}   # invoke_agent repeats their totals
CONTEXT_KEYS = (REQUEST_ID, TENANT, USER, PROMPT_VERSION)


def pseudonymize(user_oid: str, key: bytes | None = None) -> str:
    """Keyed hash of the Entra object ID: stable for joins, useless without the key.
    The key comes from Key Vault in production (TELEMETRY_HASH_KEY)."""
    key = key or os.environ.get("TELEMETRY_HASH_KEY", "dev-only-key").encode()
    return hmac.new(key, user_oid.encode(), hashlib.sha256).hexdigest()[:16]


@contextmanager
def request_context(request_id: str | None = None, *, tenant: str = "", user_oid: str = "",
                    prompt_version: str = "") -> Iterator[str]:
    """Attach the request's business context for everything that runs inside the block,
    including agents, tools, and outgoing HTTP calls (baggage propagates with W3C headers)."""
    request_id = request_id or uuid.uuid4().hex
    values = {REQUEST_ID: request_id, TENANT: tenant,
              USER: pseudonymize(user_oid) if user_oid else "", PROMPT_VERSION: prompt_version}
    ctx = context.get_current()
    for k, v in values.items():
        if v:
            ctx = baggage.set_baggage(k, v, ctx)
    token = context.attach(ctx)
    try:
        yield request_id
    finally:
        context.detach(token)


class BusinessContextProcessor(SpanProcessor):
    """Copies baggage to attributes when a span starts. Baggage alone is not exported;
    attributes are, and they land in the Properties column of AppDependencies/AppRequests.

    It also stamps app.agent.name on every span under an invoke_agent span. GenAI chat
    spans do not carry the agent name, and without it cost per agent needs a join over
    the span tree in KQL."""

    def __init__(self, static: dict[str, str] | None = None) -> None:
        self._agents: dict[int, str] = {}           # live invoke_agent span id -> agent name
        # Container Apps sets CONTAINER_APP_REVISION; canary analysis (Chapter 13) compares revisions.
        self.static = static if static is not None else {
            k: v for k, v in {REVISION: os.environ.get("CONTAINER_APP_REVISION", "")}.items() if v}

    def on_start(self, span: Span, parent_context: context.Context | None = None) -> None:
        if self.static:
            span.set_attributes(self.static)
        for key in CONTEXT_KEYS:
            value = baggage.get_baggage(key, parent_context)
            if value:
                span.set_attribute(key, str(value))
        attrs = span.attributes or {}
        parent = span.parent.span_id if span.parent else None
        agent = None
        if span.name.startswith("invoke_agent"):    # attributes may be set after start; the name is not
            agent = attrs.get("gen_ai.agent.name") or span.name.removeprefix("invoke_agent").strip()
        agent = agent or self._agents.get(parent)
        if agent:
            span.set_attribute(AGENT, str(agent))
            self._agents[span.context.span_id] = str(agent)

    def on_end(self, span: ReadableSpan) -> None:
        self._agents.pop(span.context.span_id, None)


class CostProcessor(SpanProcessor):
    """Turns token usage on GenAI chat spans into a cost metric (USD) and a token metric with
    the attributes needed for cost per request, per agent, and per tenant."""

    def __init__(self, prices: PriceTable, meter: metrics.Meter | None = None):
        self.prices = prices
        meter = meter or metrics.get_meter("ch12.cost")
        self.cost = meter.create_counter("app.llm.cost", unit="USD", description="Model cost by call")
        self.unpriced = meter.create_counter("app.llm.unpriced_calls", description="Calls with no price entry")

    def on_end(self, span: ReadableSpan) -> None:
        a = span.attributes or {}
        if a.get("gen_ai.operation.name") not in MODEL_CALL_OPERATIONS or "gen_ai.usage.input_tokens" not in a:
            return
        model = str(a.get("gen_ai.response.model") or a.get("gen_ai.request.model") or "unknown")
        dims = {"gen_ai.request.model": model,
                AGENT: str(a.get(AGENT, "")),
                TENANT: str(a.get(TENANT, "")), PROMPT_VERSION: str(a.get(PROMPT_VERSION, ""))}
        usd = self.prices.cost(model, int(a.get("gen_ai.usage.input_tokens", 0)),
                               int(a.get("gen_ai.usage.output_tokens", 0)),
                               int(a.get("gen_ai.usage.cache_read.input_tokens", 0)))
        if usd is None:
            self.unpriced.add(1, dims)
        else:
            self.cost.add(usd, dims)


def setup_telemetry(service_name: str, service_version: str, *, connection_string: str | None = None,
                    prices: PriceTable | None = None) -> None:
    """Call once at process start, before creating clients or agents."""
    from azure.monitor.opentelemetry import configure_azure_monitor
    from agent_framework.observability import enable_instrumentation
    from azure.identity import DefaultAzureCredential

    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)
    os.environ.setdefault("OTEL_RESOURCE_ATTRIBUTES", f"service.version={service_version}")
    configure_azure_monitor(
        connection_string=connection_string or os.environ["APPLICATIONINSIGHTS_CONNECTION_STRING"],
        credential=DefaultAzureCredential(),   # Entra ingestion; local auth is disabled in Bicep
        span_processors=[BusinessContextProcessor(), CostProcessor(prices or PriceTable.load())],
        enable_live_metrics=True,
    )
    # GenAI spans and metrics from Agent Framework; message content stays off in production.
    enable_instrumentation(enable_sensitive_data=False)


def connection_string_from_project(project_endpoint: str) -> str:
    """The Application Insights resource connected to the Foundry project (Observability)."""
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    with AIProjectClient(endpoint=project_endpoint, credential=DefaultAzureCredential()) as project:
        return project.telemetry.get_application_insights_connection_string()


def current_trace_id() -> str:
    return format(trace.get_current_span().get_span_context().trace_id, "032x")
