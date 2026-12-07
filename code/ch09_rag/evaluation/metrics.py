"""Section 9.5: retrieval and answer metrics.

Retrieval metrics compare retrieved passage keys with labeled relevant keys:
  Recall@K, MRR, context precision (rank-aware, RAGAS-style), context recall.
Answer metrics (faithfulness/groundedness, answer relevancy) need a judge model and
are computed by evaluators (azure-ai-evaluation, RAGAS, DeepEval); see run_eval.py.
"""
from statistics import mean, quantiles


def recall_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    return len(set(retrieved[:k]) & relevant) / len(relevant)


def reciprocal_rank(retrieved: list[str], relevant: set[str]) -> float:
    for i, key in enumerate(retrieved, 1):
        if key in relevant:
            return 1.0 / i
    return 0.0


def context_precision(retrieved: list[str], relevant: set[str]) -> float:
    """Mean of precision@i at each rank i that holds a relevant item: rewards relevant
    passages that appear early. 1.0 = all relevant passages ranked before irrelevant ones."""
    hits, total = 0, 0.0
    for i, key in enumerate(retrieved, 1):
        if key in relevant:
            hits += 1
            total += hits / i
    return total / hits if hits else 0.0


def context_recall(retrieved: list[str], relevant: set[str]) -> float:
    """Share of required evidence present anywhere in the context sent to the model."""
    return recall_at_k(retrieved, relevant, len(retrieved))


def p95(values: list[float]) -> float:
    return quantiles(values, n=20)[18] if len(values) >= 2 else (values[0] if values else 0.0)


def cost_usd(input_tokens: int, output_tokens: int, price_in_per_1m: float, price_out_per_1m: float) -> float:
    """Prices are parameters: read them from your price sheet, they change."""
    return input_tokens / 1e6 * price_in_per_1m + output_tokens / 1e6 * price_out_per_1m


def summarize(rows: list[dict], k: int = 5) -> dict:
    return {
        f"recall@{k}": mean(recall_at_k(r["retrieved"], set(r["relevant"]), k) for r in rows),
        "mrr": mean(reciprocal_rank(r["retrieved"], set(r["relevant"])) for r in rows),
        "context_precision": mean(context_precision(r["retrieved"], set(r["relevant"])) for r in rows),
        "context_recall": mean(context_recall(r["retrieved"], set(r["relevant"])) for r in rows),
        "latency_p50_ms": sorted(r["latency_ms"] for r in rows)[len(rows) // 2],
        "latency_p95_ms": p95([r["latency_ms"] for r in rows]),
        "cost_per_100_questions_usd": 100 * mean(r.get("cost_usd", 0.0) for r in rows),
    }


def gate(summary: dict, thresholds: dict) -> list[str]:
    """Return failed checks. Keys ending in _ms or _usd are maxima; others are minima."""
    failures = []
    for key, limit in thresholds.items():
        value = summary.get(key)
        if value is None:
            failures.append(f"{key}: missing")
        elif key.endswith(("_ms", "_usd")) and value > limit:
            failures.append(f"{key}={value:.3f} > {limit}")
        elif not key.endswith(("_ms", "_usd")) and value < limit:
            failures.append(f"{key}={value:.3f} < {limit}")
    return failures
