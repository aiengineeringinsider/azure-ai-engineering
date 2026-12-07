"""DeepEval: pytest-style LLM tests (run separately: `deepeval test run ...`).
Requires `pip install deepeval` and a judge model configured for Azure OpenAI.
Skipped automatically when deepeval is not installed."""
import json
import pathlib

import pytest

deepeval = pytest.importorskip("deepeval")
from deepeval import assert_test  # noqa: E402
from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric  # noqa: E402
from deepeval.test_case import LLMTestCase  # noqa: E402

REPORT = pathlib.Path("eval-report.json")
ROWS = [r for r in json.loads(REPORT.read_text())["rows"] if r["relevant"]] if REPORT.exists() else []


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_rag_answer(row):
    case = LLMTestCase(input=row["question"], actual_output=row["answer"],
                       retrieval_context=[row["context"]], expected_output=row["reference"])
    assert_test(case, [FaithfulnessMetric(threshold=0.8), AnswerRelevancyMetric(threshold=0.8)])
