"""RAGAS: reference-free and reference-based RAG metrics over the same report rows.
Requires `pip install ragas` (kept out of the core requirements). Run after run_eval.py:
    python -m ch09_rag.evaluation.ragas_eval eval-report.json
"""
import json
import sys


def main(path: str) -> None:
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings
    from ragas import EvaluationDataset, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import (Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall,
                               ResponseRelevancy)

    from common.clients import AI_SCOPE, credential
    from common.settings import get_settings
    from azure.identity import get_bearer_token_provider

    s = get_settings()
    token = get_bearer_token_provider(credential(), AI_SCOPE)
    llm = LangchainLLMWrapper(ChatOpenAI(base_url=s.openai_base_url, api_key=token, model=s.chat_deployment))
    emb = LangchainEmbeddingsWrapper(OpenAIEmbeddings(base_url=s.openai_base_url, api_key=token,
                                                      model=s.embed_deployment, dimensions=s.embed_dimensions))
    rows = [r for r in json.load(open(path))["rows"] if r["relevant"]]
    ds = EvaluationDataset.from_list([{"user_input": r["question"], "response": r["answer"],
                                       "retrieved_contexts": [r["context"]], "reference": r["reference"]}
                                      for r in rows])
    result = evaluate(ds, metrics=[Faithfulness(), ResponseRelevancy(), LLMContextPrecisionWithReference(),
                                   LLMContextRecall()], llm=llm, embeddings=emb)
    print(result)


if __name__ == "__main__":
    main(sys.argv[1])
