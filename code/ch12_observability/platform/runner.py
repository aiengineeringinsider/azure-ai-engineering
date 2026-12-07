"""Project 5: run a suite, score it, compare it with the baseline, and publish the result.

The same runner serves three callers: a developer before a pull request, the CI gate
(Chapter 13), and the nightly Container Apps job that catches drift in models, data,
and dependencies that no code change announced."""
import asyncio
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from statistics import mean

from opentelemetry import metrics

from ch09_rag.evaluation.metrics import p95, recall_at_k, reciprocal_rank
from ch12_observability.llmops.pricing import PriceTable
from ch12_observability.platform.suite import Suite
from ch12_observability.platform.targets import Observation, Target

ABSTAIN_MARKERS = ("can't find this", "cannot find this", "don't know", "do not know")
Judge = Callable[[dict, Observation], dict[str, float]]


@dataclass
class ItemResult:
    id: str
    request_id: str
    scores: dict[str, float]
    obs: Observation


@dataclass
class RunReport:
    suite: str
    application: str
    run_id: str
    started: str
    version: dict                         # app build, prompt refs, model deployments under test
    summary: dict[str, float]
    failures: list[str] = field(default_factory=list)
    regressions: list[str] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures and not self.regressions


def abstained(answer: str) -> bool:
    return any(m in answer.lower() for m in ABSTAIN_MARKERS)


def score_item(item: dict, obs: Observation, prices: PriceTable) -> dict[str, float]:
    """Deterministic, cheap metrics for one item. Keys are averaged across items by summarize()."""
    s: dict[str, float] = {"error": float(bool(obs.error)), "latency_ms": obs.latency_ms}
    usd = prices.cost(obs.model, obs.input_tokens, obs.output_tokens) if obs.model else None
    if usd is not None:
        s["cost_usd"] = usd
    if obs.error:
        return s
    if "relevant" in item:                                   # retrieval-augmented items
        relevant = set(item["relevant"])
        if relevant:
            s["recall@5"] = recall_at_k(obs.citations, relevant, 5)
            s["mrr"] = reciprocal_rank(obs.citations, relevant)
            s["citation_rate"] = float(bool(obs.citations))
        else:
            s["abstention_accuracy"] = float(abstained(obs.answer))
    if "expect_tools" in item:                               # agent task items
        called = {c["name"] for c in obs.tool_calls}
        s["task_success"] = float(set(item["expect_tools"]) <= called
                                  and not called & set(item.get("forbid_tools", [])))
    for c in obs.tool_calls:
        s.setdefault("_tool_calls", 0.0)
        s["_tool_calls"] += 1
        s["_tool_ok"] = s.get("_tool_ok", 0.0) + float(c.get("ok", False))
    return s


def summarize(results: list[ItemResult]) -> dict[str, float]:
    keys = {k for r in results for k in r.scores if not k.startswith("_")}
    out = {k: mean(r.scores[k] for r in results if k in r.scores) for k in keys}
    out["error_rate"] = out.pop("error", 0.0)
    lat = [r.scores["latency_ms"] for r in results]
    out.pop("latency_ms", None)
    out["latency_p95_ms"] = p95(lat)
    if "cost_usd" in out:
        out["cost_per_100_usd"] = 100 * out.pop("cost_usd")
    calls = sum(r.scores.get("_tool_calls", 0) for r in results)
    if calls:
        out["tool_success_rate"] = sum(r.scores.get("_tool_ok", 0) for r in results) / calls
    out["items"] = float(len(results))
    return out


def compare(summary: dict, baseline: dict | None, tolerance: dict[str, float]) -> list[str]:
    """Regression = a drop larger than the suite's tolerance for that metric. Absolute
    thresholds catch 'bad'; regression checks catch 'worse than yesterday' inside 'good'."""
    if not baseline:
        return []
    out = []
    for metric, tol in tolerance.items():
        if metric in summary and metric in baseline and summary[metric] < baseline[metric] - tol:
            out.append(f"{metric} regressed {baseline[metric]:.3f} -> {summary[metric]:.3f} (tolerance {tol})")
    return out


async def run_suite(suite: Suite, target: Target, *, prices: PriceTable, judges: dict[str, Judge] | None = None,
                    baseline: dict | None = None, version: dict | None = None) -> RunReport:
    run_id = uuid.uuid4().hex[:12]
    sem = asyncio.Semaphore(suite.concurrency)

    async def one(item: dict) -> ItemResult:
        rid = f"eval-{run_id}-{item['id']}"
        async with sem:
            obs = await target.ask(item["question"], rid)
        scores = score_item(item, obs, prices)
        if judges and not obs.error and item.get("relevant", True):
            for name in suite.judges:
                scores.update(await asyncio.to_thread(judges[name], item, obs))
        return ItemResult(item["id"], rid, scores, obs)

    results = await asyncio.gather(*(one(i) for i in suite.items()))
    summary = summarize(results)
    skipped = set() if judges else set(suite.judges)          # a fast run without judges skips their thresholds
    report = RunReport(suite=suite.name, application=suite.application, run_id=run_id,
                       started=datetime.now(UTC).isoformat(timespec="seconds"), version=version or {},
                       summary=summary,
                       failures=[f for t in suite.thresholds
                                 if t.metric not in skipped and (f := t.check(summary.get(t.metric)))],
                       regressions=compare(summary, baseline, suite.regression_tolerance),
                       items=[{"id": r.id, "request_id": r.request_id, "trace_id": r.obs.trace_id,
                               "scores": r.scores, "error": r.obs.error, "answer": r.obs.answer[:500]}
                              for r in results])
    publish_metrics(report)
    return report


def publish_metrics(report: RunReport, meter: metrics.Meter | None = None) -> None:
    """One gauge point per summary metric. Lands in AppMetrics as app.eval.score, which the
    workbook charts and the 'evaluation regression' alert queries (platform/kql/eval_scores.kql)."""
    meter = meter or metrics.get_meter("project5.eval")
    gauge = meter.create_gauge("app.eval.score", description="Evaluation summary metric")
    for name, value in report.summary.items():
        gauge.set(value, {"eval.suite": report.suite, "eval.metric": name, "eval.run_id": report.run_id,
                          "app.name": report.application, "eval.passed": report.passed,
                          "app.build": str(report.version.get("build", ""))})


def foundry_judges(model_config: dict) -> dict[str, Judge]:
    """LLM judges from azure-ai-evaluation (1 to 5 scales), wrapped as Judge callables."""
    from azure.ai.evaluation import GroundednessEvaluator, RelevanceEvaluator

    g, r = GroundednessEvaluator(model_config), RelevanceEvaluator(model_config)
    return {
        "groundedness": lambda item, obs: {"groundedness": float(g(
            query=item["question"], response=obs.answer, context=item.get("reference", ""))["groundedness"])},
        "relevance": lambda item, obs: {"relevance": float(r(query=item["question"], response=obs.answer)["relevance"])},
    }


def to_markdown(report: RunReport) -> str:
    lines = [f"## {report.suite}: {'PASS' if report.passed else 'FAIL'}",
             f"run `{report.run_id}` at {report.started}; version `{json.dumps(report.version)}`", "",
             "| metric | value |", "|---|---|"]
    lines += [f"| {k} | {v:.3f} |" for k, v in sorted(report.summary.items())]
    for title, rows in (("Threshold failures", report.failures), ("Regressions", report.regressions)):
        if rows:
            lines += ["", f"**{title}**", *[f"- {x}" for x in rows]]
    worst = [i for i in report.items if i["error"] or any(v == 0.0 for k, v in i["scores"].items()
                                                         if k in ("recall@5", "task_success", "abstention_accuracy"))]
    if worst:
        lines += ["", "**Items to inspect** (search the request ID in Application Insights)"]
        lines += [f"- `{i['id']}` request `{i['request_id']}` {i['error']}" for i in worst[:20]]
    return "\n".join(lines)


def report_json(report: RunReport) -> str:
    return json.dumps(asdict(report), indent=2, default=str)


def version_info() -> dict:
    return {"build": os.environ.get("APP_BUILD", "local"), "prompts": os.environ.get("PROMPT_REFS", ""),
            "deployment": os.environ.get("CHAT_DEPLOYMENT", "")}
