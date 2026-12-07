"""Chapter 6 tests: RAG API behaviour with fakes, the re-index message parser,
the host decision helper, and static checks on the Dockerfile and Helm values."""
import os
import pathlib

import yaml

os.environ["SKIP_WARMUP"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from ch06_containers.choose_host import Workload, choose_host  # noqa: E402
from ch06_containers.rag_api import main as api  # noqa: E402
from ch06_containers.reindex_job import parse  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parents[1] / "ch06_containers"


class FakeRetriever:
    def __init__(self, chunks):
        self.chunks = chunks

    def search(self, question, k):
        return self.chunks[:k]


class FakeGenerator:
    def answer(self, question, context):
        return f"Answer from {len(context)} sources [1].", 120, 15


def client(chunks):
    api.app.dependency_overrides[api.get_retriever] = lambda: FakeRetriever(chunks)
    api.app.dependency_overrides[api.get_generator] = lambda: FakeGenerator()
    return TestClient(api.app)


CHUNKS = [{"id": str(i), "title": f"Doc {i}", "content": "text", "source": f"s{i}.pdf", "score": 1.0}
          for i in range(1, 8)]


def test_probes():
    with client(CHUNKS) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        assert c.get("/readyz").json()["status"] == "ready"


def test_ask_returns_citations_and_version_header():
    with client(CHUNKS) as c:
        r = c.post("/ask", json={"question": "leave policy?", "top_k": 3})
        assert r.status_code == 200
        body = r.json()
        assert [x["n"] for x in body["citations"]] == [1, 2, 3]
        assert body["input_tokens"] == 120 and r.headers["x-app-version"] == body["version"]


def test_ask_without_results_does_not_call_model():
    with client([]) as c:
        body = c.post("/ask", json={"question": "unknown"}).json()
        assert body["citations"] == [] and body["output_tokens"] == 0


def test_ask_validates_input():
    with client(CHUNKS) as c:
        assert c.post("/ask", json={"question": ""}).status_code == 422
        assert c.post("/ask", json={"question": "x", "top_k": 99}).status_code == 422


def test_reindex_parse():
    assert parse(b'{"indexer": "docs-indexer"}') == "docs-indexer"
    assert parse(b'{"indexer": "x; rm -rf"}') is None
    assert parse(b"not json") is None and parse(b"{}") is None


def test_choose_host():
    assert choose_host(Workload())[0] == "Container Apps"
    assert choose_host(Workload(needs_k8s_api=True, platform_team=True))[0] == "AKS"
    assert "WARNING" in " ".join(choose_host(Workload(needs_k8s_api=True))[1])
    assert choose_host(Workload(containerized=False, event_driven_short_tasks=True))[0].startswith("Azure Functions")
    assert choose_host(Workload(needs_os_control=True))[0] == "Virtual Machines"


def test_dockerfile_hygiene():
    df = (HERE / "Dockerfile").read_text()
    assert df.count("FROM ") == 2, "multi-stage build"
    assert "\nUSER app" in df, "runs as non-root"
    assert "HEALTHCHECK" in df and 'CMD ["sh", "-c", "exec uvicorn' in df


def test_helm_values_defaults_are_safe():
    v = yaml.safe_load((HERE / "aks/rag-api/values.yaml").read_text())
    assert v["autoscaling"]["minReplicas"] >= 2 and v["pdb"]["minAvailable"] >= 1
    assert "cpu" not in v["resources"]["limits"]
    dep = (HERE / "aks/rag-api/templates/deployment.yaml").read_text()
    assert 'azure.workload.identity/use: "true"' in dep and "readOnlyRootFilesystem: true" in dep
