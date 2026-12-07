"""Section 13.5: progressive delivery with automatic rollback for Container Apps.

The controller moves traffic to a new revision in steps. At every step it compares the
canary with the stable revision on the signals users feel (errors and latency) and on
the signals only AI systems have (groundedness proxies such as citation rate, and cost
per request). It promotes only on evidence: too little traffic means 'wait', never 'pass'."""
import json
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Health:
    requests: int
    error_rate: float
    p95_ms: float
    citation_rate: float | None = None     # share of answers with at least one citation
    cost_per_request: float | None = None


@dataclass(frozen=True)
class Thresholds:
    min_requests: int = 200                # evidence needed before a step can pass
    max_error_rate: float = 0.02
    max_error_rate_delta: float = 0.005    # canary may be at most 0.5 points worse than stable
    max_p95_ratio: float = 1.25
    max_citation_drop: float = 0.05
    max_cost_ratio: float = 1.30


@dataclass
class Decision:
    action: str                            # "promote" | "wait" | "rollback"
    reasons: list[str] = field(default_factory=list)


def decide(canary: Health, stable: Health, t: Thresholds) -> Decision:
    bad = []
    if canary.error_rate > t.max_error_rate:
        bad.append(f"error rate {canary.error_rate:.3f} > {t.max_error_rate}")
    if canary.error_rate > stable.error_rate + t.max_error_rate_delta:
        bad.append(f"error rate {canary.error_rate:.3f} vs stable {stable.error_rate:.3f}")
    if stable.p95_ms and canary.p95_ms > stable.p95_ms * t.max_p95_ratio:
        bad.append(f"p95 {canary.p95_ms:.0f} ms vs stable {stable.p95_ms:.0f} ms")
    if None not in (canary.citation_rate, stable.citation_rate) and \
            canary.citation_rate < stable.citation_rate - t.max_citation_drop:
        bad.append(f"citation rate {canary.citation_rate:.2f} vs stable {stable.citation_rate:.2f}")
    if None not in (canary.cost_per_request, stable.cost_per_request) and stable.cost_per_request and \
            canary.cost_per_request > stable.cost_per_request * t.max_cost_ratio:
        bad.append(f"cost/request {canary.cost_per_request:.4f} vs stable {stable.cost_per_request:.4f}")
    # A hard failure rolls back even on little traffic: three 500s out of ten is already an answer.
    if bad and (canary.requests >= t.min_requests or canary.error_rate >= 0.2):
        return Decision("rollback", bad)
    if canary.requests < t.min_requests:
        return Decision("wait", [f"{canary.requests} requests < {t.min_requests}"] + bad)
    return Decision("promote")


class Traffic(Protocol):
    def set_weights(self, weights: dict[str, int]) -> None: ...


class HealthSource(Protocol):
    def health(self, revision: str, minutes: int) -> Health: ...


@dataclass
class Step:
    weight: int
    min_minutes: int
    max_minutes: int


DEFAULT_STEPS = [Step(5, 10, 60), Step(25, 15, 60), Step(50, 15, 60), Step(100, 0, 0)]


def rollout(traffic: Traffic, health: HealthSource, stable: str, canary: str, *, steps: list[Step] = DEFAULT_STEPS,
            thresholds: Thresholds = Thresholds(), poll_minutes: int = 5,
            sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = print) -> str:
    """Returns 'promoted' or 'rolled_back'. Each step holds at least min_minutes and passes
    when the canary has enough traffic and no regression; it rolls back on regression or
    when max_minutes pass without enough evidence."""
    for step in steps:
        traffic.set_weights({stable: 100 - step.weight, canary: step.weight})
        log(f"canary at {step.weight}%")
        if step.weight == 100:
            return "promoted"
        waited = 0
        while True:
            sleep(poll_minutes * 60)
            waited += poll_minutes
            window = max(waited, poll_minutes)
            d = decide(health.health(canary, window), health.health(stable, window), thresholds)
            log(f"  {waited} min: {d.action} {'; '.join(d.reasons)}")
            if d.action == "rollback" or (d.action == "wait" and waited >= step.max_minutes):
                traffic.set_weights({stable: 100, canary: 0})
                log(f"rolled back: {'; '.join(d.reasons) or 'not enough evidence'}")
                return "rolled_back"
            if d.action == "promote" and waited >= step.min_minutes:
                break
    return "promoted"


class AzCliTraffic:
    """Moves traffic with the Azure CLI, which the pipeline already uses after azure/login."""

    def __init__(self, resource_group: str, app: str):
        self.rg, self.app = resource_group, app

    def set_weights(self, weights: dict[str, int]) -> None:
        subprocess.run(["az", "containerapp", "ingress", "traffic", "set", "-g", self.rg, "-n", self.app,
                        "--revision-weight", *[f"{r}={w}" for r, w in weights.items()], "-o", "none"], check=True)


HEALTH_QUERY = """
let rev = '{revision}';
let since = ago({minutes}m);
let reqs = AppRequests
    | where TimeGenerated > since and tostring(Properties["app.revision"]) == rev
    | where not(tostring(Properties["app.request_id"]) startswith "eval-");
let spans = AppDependencies
    | where TimeGenerated > since and tostring(Properties["app.revision"]) == rev;
print requests      = toscalar(reqs | count),
      errors        = toscalar(reqs | where toint(ResultCode) >= 500 | count),
      p95_ms        = toscalar(reqs | summarize percentile(DurationMs, 95)),
      citation_rate = toscalar(spans | where Name == "rag.chat" and isnotempty(Properties["rag.grounded"])
                               | summarize avg(iff(tostring(Properties["rag.grounded"]) =~ "true", 1.0, 0.0))),
      tokens_in     = toscalar(spans | where tostring(Properties["gen_ai.operation.name"]) == "chat"
                               | summarize sum(toreal(Properties["gen_ai.usage.input_tokens"]))),
      tokens_out    = toscalar(spans | where tostring(Properties["gen_ai.operation.name"]) == "chat"
                               | summarize sum(toreal(Properties["gen_ai.usage.output_tokens"])))
"""


class LogAnalyticsHealth:
    """Reads revision health from the workspace with azure-monitor-query. The app's spans carry
    app.revision (from CONTAINER_APP_REVISION, Chapter 12 telemetry)."""

    def __init__(self, workspace_id: str, credential, price_in_per_1m: float, price_out_per_1m: float):
        from azure.monitor.query import LogsQueryClient

        self.client, self.ws = LogsQueryClient(credential), workspace_id
        self.prices = (price_in_per_1m, price_out_per_1m)

    def health(self, revision: str, minutes: int) -> Health:
        from datetime import timedelta

        q = HEALTH_QUERY.format(revision=revision.replace("'", ""), minutes=int(minutes))
        res = self.client.query_workspace(self.ws, q, timespan=timedelta(minutes=minutes + 5))
        rows = [dict(zip(t.columns, r)) for t in res.tables for r in t.rows]
        if not rows or not rows[0]["requests"]:
            return Health(0, 0.0, 0.0)
        r = rows[0]
        cost = ((r["tokens_in"] or 0) * self.prices[0] + (r["tokens_out"] or 0) * self.prices[1]) / 1e6
        return Health(int(r["requests"]), r["errors"] / r["requests"], float(r["p95_ms"] or 0),
                      r["citation_rate"], cost / r["requests"])


def main() -> int:
    import argparse
    import os

    from azure.identity import DefaultAzureCredential

    ap = argparse.ArgumentParser()
    ap.add_argument("--resource-group", required=True)
    ap.add_argument("--app", required=True)
    ap.add_argument("--stable", required=True)
    ap.add_argument("--canary", required=True)
    ap.add_argument("--workspace-id", required=True)
    ap.add_argument("--long", action="store_true", help="longer holds, for model or prompt changes")
    a = ap.parse_args()
    prices = json.loads(os.environ.get("CANARY_PRICES", "[0.25, 2.0]"))
    steps = [Step(s.weight, s.min_minutes * (3 if a.long else 1), s.max_minutes * (3 if a.long else 1))
             for s in DEFAULT_STEPS]
    outcome = rollout(AzCliTraffic(a.resource_group, a.app),
                      LogAnalyticsHealth(a.workspace_id, DefaultAzureCredential(), *prices),
                      a.stable, a.canary, steps=steps)
    return 0 if outcome == "promoted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
