"""Section 9.6: run the same judges as a cloud evaluation in the Foundry project, so results,
per-item scores, and history appear in the portal next to traces.

    python -m ch09_rag.evaluation.foundry_eval eval-report.json
"""
import json
import sys
import time

from common.clients import project_client
from common.settings import get_settings


def main(report_path: str) -> None:
    s = get_settings()
    rows = [r for r in json.load(open(report_path))["rows"] if r["relevant"]]
    client = project_client().get_openai_client()

    def judge(name: str, evaluator: str, mapping: dict) -> dict:
        return {"type": "azure_ai_evaluator", "name": name, "evaluator_name": evaluator,
                "initialization_parameters": {"deployment_name": s.chat_deployment},
                "data_mapping": mapping}

    ev = client.evals.create(
        name="project1-rag",
        data_source_config={"type": "custom", "include_sample_schema": False, "item_schema": {
            "type": "object", "required": ["query", "context", "response"],
            "properties": {"query": {"type": "string"}, "context": {"type": "string"},
                           "response": {"type": "string"}, "ground_truth": {"type": "string"}}}},
        testing_criteria=[
            judge("groundedness", "builtin.groundedness",
                  {"query": "{{item.query}}", "context": "{{item.context}}", "response": "{{item.response}}"}),
            judge("relevance", "builtin.relevance",
                  {"query": "{{item.query}}", "response": "{{item.response}}"}),
            judge("retrieval", "builtin.retrieval",
                  {"query": "{{item.query}}", "context": "{{item.context}}"}),
        ])
    run = client.evals.runs.create(
        eval_id=ev.id, name=f"run-{int(time.time())}",
        data_source={"type": "jsonl", "source": {"type": "file_content", "content": [
            {"item": {"query": r["question"], "context": r["context"], "response": r["answer"],
                      "ground_truth": r["reference"]}} for r in rows]}})
    while run.status in ("queued", "in_progress"):
        time.sleep(10)
        run = client.evals.runs.retrieve(run_id=run.id, eval_id=ev.id)
    print(run.status, run.result_counts, getattr(run, "report_url", ""))


if __name__ == "__main__":
    main(sys.argv[1])
