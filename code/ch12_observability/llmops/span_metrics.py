"""Section 12.2: LLMOps metrics computed from spans.

The same functions run on spans from an in-memory exporter (tests, offline evaluation)
and on rows returned by a KQL query (Name, Success, DurationMs, Properties), because
both are reduced to SpanRecord first. Keeping one definition of each metric avoids the
classic problem of the dashboard and the CI gate disagreeing about what "tool success" means."""
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import quantiles

from ch12_observability.llmops.pricing import PriceTable
from ch12_observability.llmops.telemetry import MODEL_CALL_OPERATIONS, REQUEST_ID


@dataclass
class SpanRecord:
    name: str
    ok: bool
    duration_ms: float
    attributes: dict = field(default_factory=dict)

    @property
    def operation(self) -> str:
        return str(self.attributes.get("gen_ai.operation.name", self.name.split(" ")[0]))


def from_otel(span) -> SpanRecord:
    from opentelemetry.trace import StatusCode

    return SpanRecord(span.name, span.status.status_code != StatusCode.ERROR,
                      (span.end_time - span.start_time) / 1e6, dict(span.attributes or {}))


def from_kql(row: dict) -> SpanRecord:
    return SpanRecord(row["Name"], bool(row["Success"]), float(row["DurationMs"]), dict(row["Properties"]))


def _p95(values: list[float]) -> float:
    return quantiles(values, n=20)[18] if len(values) >= 2 else (values[0] if values else 0.0)


def tool_success(spans: list[SpanRecord]) -> dict[str, dict]:
    """Per tool: calls, success rate, and refusals. A refusal by policy (Chapter 10) is not a
    tool failure: it is the system working, so it is counted separately."""
    out: dict[str, dict] = defaultdict(lambda: {"calls": 0, "ok": 0, "refused": 0})
    for s in spans:
        if s.operation != "execute_tool":
            continue
        name = str(s.attributes.get("gen_ai.tool.name", s.name.removeprefix("execute_tool ")))
        row = out[name]
        row["calls"] += 1
        outcome = s.attributes.get("tool.outcome")      # set by the Chapter 10 policy middleware
        if outcome == "refused":
            row["refused"] += 1
        elif s.ok and outcome != "error":
            row["ok"] += 1
    for row in out.values():
        attempted = row["calls"] - row["refused"]
        row["success_rate"] = row["ok"] / attempted if attempted else 1.0
    return dict(out)


def per_request(spans: list[SpanRecord], prices: PriceTable) -> dict[str, dict]:
    """Tokens, cost, model calls, and tool calls per business request ID."""
    out: dict[str, dict] = defaultdict(lambda: {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
                                                "model_calls": 0, "tool_calls": 0, "errors": 0,
                                                "unpriced": 0})
    for s in spans:
        rid = s.attributes.get(REQUEST_ID)
        if not rid:
            continue
        row = out[rid]
        row["errors"] += 0 if s.ok else 1
        if s.operation == "execute_tool":
            row["tool_calls"] += 1
        if s.operation in MODEL_CALL_OPERATIONS and "gen_ai.usage.input_tokens" in s.attributes:
            i, o = int(s.attributes["gen_ai.usage.input_tokens"]), int(s.attributes.get("gen_ai.usage.output_tokens", 0))
            model = str(s.attributes.get("gen_ai.response.model") or s.attributes.get("gen_ai.request.model"))
            row["input_tokens"] += i
            row["output_tokens"] += o
            row["model_calls"] += 1
            usd = prices.cost(model, i, o, int(s.attributes.get("gen_ai.usage.cache_read.input_tokens", 0)))
            if usd is None:
                row["unpriced"] += 1
            else:
                row["cost_usd"] += usd
    return dict(out)


def agent_latency(spans: list[SpanRecord]) -> dict[str, dict]:
    by_agent: dict[str, list[float]] = defaultdict(list)
    for s in spans:
        if s.operation == "invoke_agent":
            by_agent[str(s.attributes.get("gen_ai.agent.name", s.name))].append(s.duration_ms)
    return {a: {"runs": len(v), "p95_ms": _p95(v), "max_ms": max(v)} for a, v in by_agent.items()}


def safety_rate(spans: list[SpanRecord]) -> float:
    """Share of model calls whose input or output a guardrail flagged (app.safety.flagged is set
    by the application from the content filter results, Chapter 7)."""
    calls = [s for s in spans if s.operation == "chat"]
    return sum(1 for s in calls if s.attributes.get("app.safety.flagged")) / len(calls) if calls else 0.0
