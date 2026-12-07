"""Project 1 evaluation suite: retrieval metrics, LLM-judged answer quality, abstention,
latency, and cost, with a pass/fail gate for CI (Chapter 13).

    python -m ch09_rag.evaluation.run_eval --data ch09_rag/evaluation/golden.jsonl \
        --thresholds ch09_rag/evaluation/thresholds.json --out eval-report.json
Exit code 1 if any threshold fails.
"""
import argparse
import json
import sys
import time
from statistics import mean

from ch09_rag.evaluation.metrics import cost_usd, gate, summarize
from ch09_rag.prompting import build_prompt, extract_citations

ABSTAIN = "can't find this"


def key(passage) -> str:
    return passage.section.split(" > ")[-1]


def run_pipeline(item: dict, retriever, client, deployment: str, prices: tuple[float, float]) -> dict:
    t0 = time.perf_counter()
    passages = retriever.search(item["question"], item["groups"], k=5)
    if passages:
        p = build_prompt(item["question"], passages)
        resp = client.responses.create(model=deployment, instructions=p.instructions,
                                       input=p.input, max_output_tokens=700)
        answer, cites, _ = extract_citations(resp.output_text, p.used)
        tin, tout = resp.usage.input_tokens, resp.usage.output_tokens
        context = "\n\n".join(x.context for x in p.used)
    else:
        answer, cites, tin, tout, context = "I can't find this in the documents I can access.", [], 0, 0, ""
    return {
        "id": item["id"], "question": item["question"], "relevant": item["relevant"],
        "reference": item.get("reference", ""), "retrieved": [key(x) for x in passages],
        "answer": answer, "context": context, "citations": len(cites),
        "latency_ms": int((time.perf_counter() - t0) * 1000),
        "cost_usd": cost_usd(tin, tout, *prices),
    }


def judge(rows: list[dict], model_config: dict) -> dict:
    """LLM-as-judge with azure-ai-evaluation (1-5 scales). Only rows that should be answered."""
    from azure.ai.evaluation import GroundednessEvaluator, RelevanceEvaluator

    g, r = GroundednessEvaluator(model_config), RelevanceEvaluator(model_config)
    answerable = [x for x in rows if x["relevant"]]
    for x in answerable:
        x["groundedness"] = g(query=x["question"], context=x["context"], response=x["answer"])["groundedness"]
        x["relevance"] = r(query=x["question"], response=x["answer"])["relevance"]
    return {"groundedness": mean(x["groundedness"] for x in answerable),
            "relevance": mean(x["relevance"] for x in answerable)}


def abstention_accuracy(rows: list[dict]) -> float:
    """Unanswerable or unauthorized questions must be declined, never answered."""
    should = [x for x in rows if not x["relevant"]]
    return mean(ABSTAIN in x["answer"].lower() for x in should) if should else 1.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--thresholds", required=True)
    ap.add_argument("--out", default="eval-report.json")
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--price-in", type=float, default=0.25, help="USD per 1M input tokens (check price sheet)")
    ap.add_argument("--price-out", type=float, default=2.00, help="USD per 1M output tokens")
    a = ap.parse_args(argv)

    from common.clients import credential, openai_client, search_client
    from common.settings import get_settings
    from ch09_rag.retrieval import HybridRetriever

    s = get_settings()
    items = [json.loads(line) for line in open(a.data) if line.strip()]
    rows = [run_pipeline(i, HybridRetriever(search_client()), openai_client(), s.chat_deployment,
                         (a.price_in, a.price_out)) for i in items]
    summary = summarize([x for x in rows if x["relevant"]])
    summary["abstention_accuracy"] = abstention_accuracy(rows)
    if not a.no_judge:
        summary |= judge(rows, {"azure_endpoint": f"https://{s.foundry_resource}.openai.azure.com",
                                "azure_deployment": s.chat_deployment, "credential": credential()})
    thresholds = json.load(open(a.thresholds))
    if a.no_judge:
        thresholds = {k: v for k, v in thresholds.items() if k not in ("groundedness", "relevance")}
    failures = gate(summary, thresholds)
    json.dump({"summary": summary, "failures": failures, "rows": rows}, open(a.out, "w"), indent=2)
    for k, v in summary.items():
        print(f"{k:28s} {v:8.3f}")
    print("PASS" if not failures else "FAIL: " + "; ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
