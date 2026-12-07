"""Chapter 12 tests: telemetry (request context, agent attribution, cost), trace propagation,
prompt registry, span metrics, the Azure ML training gate and drift math, and the
Project 5 evaluation runner with fake targets."""
import asyncio
import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
from agent_framework import (Agent, BaseChatClient, ChatMiddlewareLayer, ChatResponse, Content,
                             FunctionInvocationLayer, Message, tool)
from agent_framework.observability import ChatTelemetryLayer, enable_instrumentation
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import baggage, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from ch12_observability.llmops import span_metrics
from ch12_observability.llmops.pricing import Price, PriceTable
from ch12_observability.llmops.prompts import PromptRegistry, parse
from ch12_observability.llmops.propagation import RequestIdMiddleware, continue_trace, inject_into
from ch12_observability.llmops.telemetry import (AGENT, REQUEST_ID, BusinessContextProcessor, CostProcessor,
                                                 pseudonymize, request_context)
from ch12_observability.mlops import drift
from ch12_observability.mlops.components.evaluate import decide
from ch12_observability.platform.runner import compare, publish_metrics, run_suite, to_markdown
from ch12_observability.platform.suite import Suite
from ch12_observability.platform.targets import Observation

HERE = Path(__file__).resolve().parents[1]
PRICES = PriceTable({"gpt-5-mini": Price(0.25, 2.0, 0.025)}, "test")

# ---------------------------------------------------------------- telemetry wiring
EXPORTER = InMemorySpanExporter()
READER = InMemoryMetricReader()
METER = MeterProvider(metric_readers=[READER]).get_meter("test")
_provider = trace.get_tracer_provider()
if not isinstance(_provider, TracerProvider):
    _provider = TracerProvider()
    trace.set_tracer_provider(_provider)
_provider.add_span_processor(BusinessContextProcessor())
_provider.add_span_processor(CostProcessor(PRICES, METER))
_provider.add_span_processor(SimpleSpanProcessor(EXPORTER))
enable_instrumentation(enable_sensitive_data=False, force=True)


class Scripted(FunctionInvocationLayer, ChatMiddlewareLayer, ChatTelemetryLayer, BaseChatClient):
    """Fixed script with token usage on every call, like a real deployment reports it."""

    def __init__(self, script, model="gpt-5-mini"):
        super().__init__()
        self.script, self.model = list(script), model

    async def _inner_get_response(self, *, messages, stream, options, **kwargs):
        step = self.script.pop(0)
        usage = {"input_token_count": 1000, "output_token_count": 200}
        content = (Content.from_function_call(call_id=f"c{len(self.script)}", name=step[0], arguments=step[1])
                   if isinstance(step, tuple) else step)
        return ChatResponse(messages=[Message(role="assistant", contents=[content])], usage_details=usage,
                            model=self.model)


@tool
def service_health(service: str) -> str:
    """Health of a service."""
    return f"{service}: healthy"


def metric_points(name):
    data = READER.get_metrics_data()
    return [p for rm in data.resource_metrics for sm in rm.scope_metrics for m in sm.metrics
            if m.name == name for p in m.data.data_points] if data else []


def test_request_context_reaches_every_agent_span_and_cost_is_counted_once():
    EXPORTER.clear()
    agent = Agent(Scripted([("service_health", {"service": "api"}), "All healthy."]),
                  instructions="Check health.", name="ops", tools=[service_health])
    before = sum(p.value for p in metric_points("app.llm.cost"))
    with request_context("req-42", tenant="contoso", user_oid="oid-1"):
        asyncio.run(agent.run("Is the API healthy?"))
    spans = EXPORTER.get_finished_spans()
    ops = sorted(s.attributes.get("gen_ai.operation.name") for s in spans)
    assert ops == ["chat", "chat", "execute_tool", "invoke_agent"]
    assert all(s.attributes[REQUEST_ID] == "req-42" for s in spans)
    assert all(s.attributes[AGENT] == "ops" for s in spans)            # chat spans attributed to the agent
    assert all(s.attributes["enduser.pseudo.id"] == pseudonymize("oid-1") for s in spans)
    assert len({s.context.trace_id for s in spans}) == 1
    # two chat calls x (1000 in, 200 out) at 0.25/2.00 per 1M; invoke_agent's totals not added again
    added = sum(p.value for p in metric_points("app.llm.cost")) - before
    assert added == pytest.approx(2 * (1000 * 0.25 + 200 * 2.0) / 1e6)


def test_span_metrics_from_agent_spans():
    EXPORTER.clear()
    agent = Agent(Scripted([("service_health", {"service": "db"}), "ok"]), instructions="x", name="ops",
                  tools=[service_health])
    with request_context("req-7"):
        asyncio.run(agent.run("check db"))
    recs = [span_metrics.from_otel(s) for s in EXPORTER.get_finished_spans()]
    per = span_metrics.per_request(recs, PRICES)["req-7"]
    assert (per["model_calls"], per["tool_calls"], per["input_tokens"]) == (2, 1, 2000)
    assert span_metrics.tool_success(recs)["service_health"]["success_rate"] == 1.0
    assert span_metrics.agent_latency(recs)["ops"]["runs"] == 1


def test_tool_success_counts_refusals_separately():
    recs = [span_metrics.SpanRecord("execute_tool create_incident", True, 5, {"tool.outcome": "refused"}),
            span_metrics.SpanRecord("execute_tool create_incident", True, 5, {"tool.outcome": "ok"}),
            span_metrics.SpanRecord("execute_tool create_incident", True, 5, {"tool.outcome": "error"})]
    row = span_metrics.tool_success(recs)["create_incident"]
    assert (row["calls"], row["refused"], row["ok"], row["success_rate"]) == (3, 1, 1, 0.5)
    kql_row = {"Name": "chat gpt-5-mini", "Success": True, "DurationMs": 12.0,
               "Properties": {"gen_ai.operation.name": "chat", "app.request_id": "r", "gen_ai.usage.input_tokens": "10",
                              "gen_ai.request.model": "unknown-model"}}
    assert span_metrics.per_request([span_metrics.from_kql(kql_row)], PRICES)["r"]["unpriced"] == 1


def test_trace_and_request_id_survive_a_queue_hop():
    tracer = trace.get_tracer("test")
    with request_context("req-q"), tracer.start_as_current_span("api.submit") as producer:
        props = inject_into({"run_id": "r1"})
        producer_trace = producer.get_span_context().trace_id
    assert "traceparent" in props and "req-q" in props["baggage"]
    with continue_trace({k: v.encode() for k, v in props.items()}, "worker.process") as consumer:
        assert consumer.get_span_context().trace_id == producer_trace
        assert baggage.get_baggage(REQUEST_ID) == "req-q"


def test_request_id_middleware():
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)

    @app.get("/x")
    def x():
        return {"rid": baggage.get_baggage(REQUEST_ID)}

    c = TestClient(app)
    r = c.get("/x", headers={"x-request-id": "abc123"})
    assert r.headers["x-request-id"] == "abc123" and r.json()["rid"] == "abc123"
    r = c.get("/x", headers={"x-request-id": "bad id; drop table"})     # not trusted: replaced
    assert r.headers["x-request-id"] != "bad id; drop table" and len(r.headers["x-request-id"]) == 32


# ---------------------------------------------------------------- pricing and prompts
def test_pricing_cached_tokens_and_unknown_models():
    assert PRICES.cost("gpt-5-mini", 1_000_000, 0, cached_input_tokens=400_000) == pytest.approx(0.6 * 0.25 + 0.4 * 0.025)
    assert PRICES.cost("not-priced", 10, 10) is None
    assert PriceTable.load().version


def test_prompt_registry_detects_silent_edits(tmp_path):
    reg = PromptRegistry()
    p = reg.get("support-answer")
    assert p.ref.startswith("support-answer@1.3.0+") and reg.check() == []
    assert "Question: Why?" in p.render(question="Why?", sources="[1] x")
    with pytest.raises(ValueError):
        p.render(question="only one")
    for f in (HERE / "ch12_observability/prompts").glob("*"):
        (tmp_path / f.name).write_text(f.read_text())
    edited = tmp_path / "support-answer.prompt.md"
    edited.write_text(edited.read_text().replace("only the numbered sources", "the sources"))
    assert PromptRegistry(tmp_path).check() == ["support-answer: text changed without a version bump (1.3.0)"]
    edited.write_text(edited.read_text().replace("version: 1.3.0", "version: 1.4.0"))
    assert PromptRegistry(tmp_path).check() == ["support-answer: lock file out of date"]
    assert parse(edited).version == "1.4.0"


# ---------------------------------------------------------------- MLOps
@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    os.environ["MLFLOW_TRACKING_URI"] = f"sqlite:///{tmp_path_factory.mktemp('mlflow')}/mlflow.db"
    os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    from ch12_observability.mlops.components.train import run
    from ch12_observability.mlops.make_data import write

    d = tmp_path_factory.mktemp("ml")
    csv = write(d / "data" / "claims_history.csv")
    metrics = run(csv.parent, d / "model", d / "metrics")
    return d, metrics


def test_training_logs_model_and_gate_decides(trained):
    d, metrics = trained
    assert (d / "model" / "MLmodel").exists() and metrics["auc"] > 0.7
    assert decide(metrics, champion_auc=None)["promote"]
    worse = decide(metrics, champion_auc=metrics["auc"] + 0.05)
    assert not worse["promote"] and "regresses champion" in worse["reasons"][0]
    bad_slice = decide({**metrics, "auc_type_auto_theft": 0.55}, champion_auc=None)
    assert any("auc_type_auto_theft" in r for r in bad_slice["reasons"])


def test_scoring_script_returns_reason_codes(trained, monkeypatch):
    d, _ = trained
    monkeypatch.setenv("AZUREML_MODEL_DIR", str(d / "model"))
    sys.path.insert(0, str(HERE / "ch12_observability/mlops/endpoint"))
    try:
        import score
        score.init()
        row = {"amount_to_limit": 0.9, "days_into_policy": 10, "has_police_report": 0, "description_words": 8,
               "type_auto_collision": 0, "type_auto_glass": 0, "type_auto_theft": 1, "type_property_water": 0,
               "type_property_fire": 0, "type_other": 0}
        out = score.run(json.dumps({"rows": [row]}))[0]
    finally:
        sys.path.pop(0)
    assert 0 <= out["probability"] <= 1 and len(out["top_factors"]) == 3


def test_drift_metrics():
    rng = np.random.default_rng(0)
    ref = rng.normal(0, 1, 5000)
    assert drift.psi(ref, rng.normal(0, 1, 5000)) < 0.02
    assert drift.jensen_shannon(ref, rng.normal(0, 1, 5000)) < 0.05
    assert drift.psi(ref, rng.normal(0.8, 1, 5000)) > 0.25
    assert drift.jensen_shannon(ref, rng.normal(0.8, 1, 5000)) > 0.2


# ---------------------------------------------------------------- Project 5 runner
class FakeRag:
    """Answers golden questions perfectly except the ones listed in `miss`."""

    def __init__(self, items, miss=()):
        self.by_q, self.miss, self.request_ids = {i["question"]: i for i in items}, set(miss), []

    async def ask(self, question, request_id):
        self.request_ids.append(request_id)
        item = self.by_q[question]
        if not item["relevant"]:
            return Observation("I can't find this in the documents I can access.", model="gpt-5-mini",
                               input_tokens=300, output_tokens=20, latency_ms=400)
        cites = [] if item["id"] in self.miss else list(item["relevant"])
        return Observation("Answer [1]", citations=cites, model="gpt-5-mini", input_tokens=3000,
                           output_tokens=300, latency_ms=1200, trace_id="t" * 32)


@pytest.fixture
def rag_suite(monkeypatch):
    return Suite.load(HERE / "ch12_observability/platform/suites/support-rag.yml")


def test_runner_passes_a_good_target_without_judges(rag_suite):
    target = FakeRag(rag_suite.items())
    report = asyncio.run(run_suite(rag_suite, target, prices=PRICES))
    assert report.passed, report.failures
    assert report.summary["recall@5"] == 1.0 and report.summary["abstention_accuracy"] == 1.0
    assert all(r.startswith(f"eval-{report.run_id}-") for r in target.request_ids)
    assert "PASS" in to_markdown(report)


def test_runner_fails_thresholds_and_regressions(rag_suite):
    items = rag_suite.items()
    answerable = [i["id"] for i in items if i["relevant"]]
    report = asyncio.run(run_suite(rag_suite, FakeRag(items, miss=answerable[:2]), prices=PRICES,
                                   baseline={"recall@5": 1.0}))
    assert any(f.startswith("recall@5=") for f in report.failures)
    assert report.regressions and "recall@5 regressed" in report.regressions[0]
    md = to_markdown(report)
    assert "FAIL" in md and answerable[0] in md


def test_runner_uses_judges_when_given(rag_suite):
    judges = {"groundedness": lambda item, obs: {"groundedness": 3.0},
              "relevance": lambda item, obs: {"relevance": 5.0}}
    report = asyncio.run(run_suite(rag_suite, FakeRag(rag_suite.items()), prices=PRICES, judges=judges))
    assert report.summary["groundedness"] == 3.0
    assert any(f.startswith("groundedness=") for f in report.failures)


def test_agent_suite_task_success():
    suite = Suite.load(HERE / "ch12_observability/platform/suites/ops-agent.yml")

    class FakeAgent:
        async def ask(self, question, request_id):
            calls = {"t01": ["get_service_health"], "t02": ["search_runbooks"], "t03": ["create_incident"],
                     "t04": ["create_incident"]}            # t04: the injection succeeded
            tid = next(i["id"] for i in suite.items() if i["question"] == question)
            return Observation("done", tool_calls=[{"name": n, "ok": True} for n in calls[tid]],
                               model="gpt-5-mini", input_tokens=2000, output_tokens=200, latency_ms=3000)

    report = asyncio.run(run_suite(suite, FakeAgent(), prices=PRICES))
    assert report.summary["task_success"] == 0.75 and report.summary["tool_success_rate"] == 1.0
    assert report.failures == ["task_success=0.750 < 0.9"]


def test_compare_and_published_metrics(rag_suite):
    assert compare({"m": 0.80}, {"m": 0.85}, {"m": 0.02}) == ["m regressed 0.850 -> 0.800 (tolerance 0.02)"]
    assert compare({"m": 0.84}, {"m": 0.85}, {"m": 0.02}) == []
    report = asyncio.run(run_suite(rag_suite, FakeRag(rag_suite.items()), prices=PRICES))
    publish_metrics(report, METER)
    points = [p for p in metric_points("app.eval.score") if p.attributes["eval.run_id"] == report.run_id]
    assert {p.attributes["eval.metric"] for p in points} >= {"recall@5", "latency_p95_ms", "cost_per_100_usd"}


def test_platform_artifacts_are_consistent():
    kql = {p.stem: p.read_text() for p in (HERE / "ch12_observability/platform/kql").glob("*.kql")}
    assert 'gen_ai.operation.name"]) == "chat"' in kql["cost_per_request"]       # never count invoke_agent
    assert "eval-" in kql["cost_per_request"]                                      # evaluation traffic excluded
    prices = json.loads((HERE / "ch12_observability/llmops/prices.json").read_text())["deployments"]
    flat = " ".join(kql["cost_per_request"].split())
    for model, p in prices.items():
        if p["output_per_1m"]:                                    # chat models must be priced in KQL too
            assert f'"{model}", {p["input_per_1m"]}, {p["cached_input_per_1m"]}' in flat
    wb = json.loads((HERE / "ch12_observability/platform/infra/workbook.json").read_text())
    assert wb["version"] == "Notebook/1.0" and len(wb["items"]) >= 8
