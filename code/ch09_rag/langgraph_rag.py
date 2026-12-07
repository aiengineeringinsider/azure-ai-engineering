"""Section 9.7: the same retrieval and prompt, orchestrated as a LangGraph graph with
corrective retrieval: if the retrieved passages are judged insufficient, rewrite the
query and retrieve once more before answering.

    START -> retrieve -> grade --(enough)--> generate -> END
                           \\--(weak, 1 retry)--> rewrite -> retrieve
"""
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from ch09_rag.prompting import build_prompt, extract_citations


class RagState(TypedDict, total=False):
    question: str
    query: str
    groups: list[str]
    passages: list
    attempts: int
    answer: str
    citations: list


def make_graph(retriever, llm, min_reranker: float = 2.0):
    """`llm` is a LangChain chat model (ChatOpenAI against the v1 endpoint, keyless)."""

    def retrieve(state: RagState) -> RagState:
        q = state.get("query") or state["question"]
        return {"passages": retriever.search(q, state["groups"], k=5),
                "attempts": state.get("attempts", 0) + 1}

    def grade(state: RagState) -> Literal["generate", "rewrite"]:
        best = max((p.reranker or 0 for p in state["passages"]), default=0)
        return "generate" if best >= min_reranker or state["attempts"] >= 2 else "rewrite"

    def rewrite(state: RagState) -> RagState:
        msg = llm.invoke([("system", "Rewrite the question as a precise search query for an HR policy "
                                     "index. Output only the query."),
                          ("user", state["question"])])
        return {"query": msg.content.strip()}

    def generate(state: RagState) -> RagState:
        if not state["passages"]:
            return {"answer": "I can't find this in the documents I can access.", "citations": []}
        p = build_prompt(state["question"], state["passages"])
        msg = llm.invoke([("system", p.instructions), ("user", p.input)])
        answer, cites, _ = extract_citations(msg.content, p.used)
        return {"answer": answer, "citations": cites}

    g = StateGraph(RagState)
    g.add_node("retrieve", retrieve)
    g.add_node("rewrite", rewrite)
    g.add_node("generate", generate)
    g.add_edge(START, "retrieve")
    g.add_conditional_edges("retrieve", grade, {"generate": "generate", "rewrite": "rewrite"})
    g.add_edge("rewrite", "retrieve")
    g.add_edge("generate", END)
    return g.compile()


def azure_chat_model():
    from azure.identity import get_bearer_token_provider
    from langchain_openai import ChatOpenAI

    from common.clients import AI_SCOPE, credential
    from common.settings import get_settings

    s = get_settings()
    return ChatOpenAI(base_url=s.openai_base_url, model=s.chat_deployment,
                      api_key=get_bearer_token_provider(credential(), AI_SCOPE),   # keyless
                      max_retries=3)


if __name__ == "__main__":
    from ch09_rag.retrieval import HybridRetriever
    from common.clients import search_client

    graph = make_graph(HybridRetriever(search_client()), azure_chat_model())
    out = graph.invoke({"question": "how long is leave when you have a baby?", "groups": ["hr-all"]})
    print(out["answer"])
