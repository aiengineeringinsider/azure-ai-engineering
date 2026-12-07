from types import SimpleNamespace

from fastapi.testclient import TestClient

from ch05_identity.app import main
from common.settings import Settings


class FakeResponses:
    def create(self, **kw):
        assert kw["model"] == "test-deployment" and kw["max_output_tokens"] == 300
        return SimpleNamespace(output_text="A private endpoint is a private IP for a PaaS service.",
                               usage=SimpleNamespace(input_tokens=21, output_tokens=12))


def client():
    main.app.dependency_overrides[main.get_settings] = lambda: Settings(chat_deployment="test-deployment")
    main.app.dependency_overrides[main.openai_client] = lambda: SimpleNamespace(responses=FakeResponses())
    return TestClient(main.app)  # no lifespan: TestClient used without `with`


def test_healthz():
    assert client().get("/healthz").json() == {"status": "ok"}


def test_ask_returns_answer_and_usage():
    r = client().post("/ask", json={"question": "What is a private endpoint?"})
    assert r.status_code == 200
    assert r.json()["input_tokens"] == 21


def test_ask_validates_input():
    assert client().post("/ask", json={"question": ""}).status_code == 422


def test_dns_classification():
    from ch05_identity.check_dns import classify
    assert classify(["10.20.2.5"]) == "PRIVATE"
    assert classify(["20.42.1.7"]) == "PUBLIC"
    assert classify(["10.20.2.5", "20.42.1.7"]) == "MIXED"
    assert classify([]) == "UNRESOLVED"
