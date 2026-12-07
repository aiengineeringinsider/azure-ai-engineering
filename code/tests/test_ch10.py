"""Chapter 10 tests: MCP server tools and Entra auth over HTTP, tool policy, memory,
the agent loop with approvals through the API, and the Agent Service turn loop."""
import asyncio
import base64
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from agent_framework import (BaseChatClient, ChatMiddlewareLayer, ChatResponse, Content,
                             FunctionInvocationLayer, Message, tool)
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from starlette.testclient import TestClient as StarletteClient

from ch10_agents import agent_app, agent_service
from ch10_agents.mcp_server.auth import EntraTokenVerifier
from ch10_agents.mcp_server.server import Caller as McpCaller, asgi_app, build_server
from ch10_agents.memory import Fact, InMemoryStore, LongTermMemory, make_memory_tools
from ch10_agents.ops_data import IncidentStore
from ch10_agents.policy import OPS_POLICY, Caller, RunBudget


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ MCP server
def test_mcp_tools_annotations_and_search():
    s = build_server()
    tools = {t.name: t for t in run(s.list_tools())}
    assert set(tools) == {"search_runbooks", "get_service_health", "create_incident"}
    assert tools["search_runbooks"].annotations.read_only_hint is True
    assert tools["create_incident"].annotations.idempotent_hint is True
    res = run(s.call_tool("search_runbooks", {"query": "search throttling replicas"}))
    assert res.structured_content["result"][0]["id"] == "RB-101"


def test_mcp_create_incident_role_validation_and_idempotency():
    store = IncidentStore()
    writer = build_server(store, caller=lambda: McpCaller("u1", frozenset({"Incidents.Write"})))
    args = {"title": "Search latency", "service": "search", "severity": 2, "idempotency_key": "k1"}
    first = run(writer.call_tool("create_incident", args))
    again = run(writer.call_tool("create_incident", args))
    assert first.content[0].text == again.content[0].text and len(store.list_open()) == 1
    with pytest.raises(ToolError, match="severity"):
        run(writer.call_tool("create_incident", {**args, "severity": 9, "idempotency_key": "k2"}))
    reader = build_server(store, caller=lambda: McpCaller("u2", frozenset()))
    with pytest.raises(ToolError, match="Incidents.Write"):
        run(reader.call_tool("create_incident", {**args, "idempotency_key": "k3"}))


TENANT = "11111111-1111-1111-1111-111111111111"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(**over):
    now = int(time.time())
    claims = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": "api://ops-mcp", "oid": "mi-1",
              "azp": "agent-app", "iat": now, "exp": now + 600, "roles": ["Incidents.Write"]}
    claims.update(over)
    return jwt.encode(claims, KEY, algorithm="RS256")


@pytest.fixture
def mcp_http():
    verifier = EntraTokenVerifier(tenant_id=TENANT, audiences=["api://ops-mcp"], resolve_key=lambda t: KEY.public_key())
    auth = AuthSettings(issuer_url=f"https://login.microsoftonline.com/{TENANT}/v2.0",
                        resource_server_url="https://ops-mcp.example.com", validate_token_resource=False)
    app = asgi_app(build_server(verifier=verifier, auth=auth), "ops-mcp.example.com")
    with StarletteClient(app, base_url="https://ops-mcp.example.com") as c:
        yield c


CALL = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "create_incident", "arguments": {
    "title": "Search latency", "service": "search", "severity": 2, "idempotency_key": "k"}}}
H = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-11-25"}


@pytest.mark.parametrize("tok,status", [
    (None, 401), (token(aud="api://someone-else"), 401), (token(exp=int(time.time()) - 3600), 401),
    (token(iss="https://login.microsoftonline.com/other/v2.0"), 401), (token(), 200)])
def test_mcp_http_requires_valid_entra_token(mcp_http, tok, status):
    headers = {**H, **({"authorization": f"Bearer {tok}"} if tok else {})}
    r = mcp_http.post("/mcp", json=CALL, headers=headers)
    assert r.status_code == status
    if status == 401:
        assert "resource_metadata" in r.headers["www-authenticate"]


def test_mcp_http_missing_role_is_tool_error_and_health_is_open(mcp_http):
    r = mcp_http.post("/mcp", json=CALL, headers={**H, "authorization": f"Bearer {token(roles=[])}"})
    assert r.json()["result"]["isError"] is True
    assert mcp_http.get("/healthz").text == "ok"
    assert mcp_http.post("/mcp", json=CALL, headers={**H, "host": "evil.example.net",
                                                     "authorization": f"Bearer {token()}"}).status_code == 421


# ------------------------------------------------------------------ policy
def test_policy_decisions():
    user, responder = Caller("u"), Caller("r", frozenset({"Ops.Responder"}))
    ok = {"title": "x" * 10, "service": "search", "severity": 3, "idempotency_key": "k"}
    assert OPS_POLICY.decide("delete_everything", {}, responder, RunBudget()) .startswith("tool 'delete_everything'")
    assert "not authorized" in OPS_POLICY.decide("create_incident", ok, user, RunBudget())
    assert OPS_POLICY.decide("create_incident", ok, responder, RunBudget()) is None
    assert "on-call lead" in OPS_POLICY.decide("create_incident", {**ok, "severity": 1}, responder, RunBudget())
    assert "budget" in OPS_POLICY.decide("get_service_health", {}, user, RunBudget(max_tool_calls=0))
    assert "one write" in OPS_POLICY.decide("create_incident", ok, responder, RunBudget(writes=1))


# ------------------------------------------------------------------ scripted model
class Scripted(FunctionInvocationLayer, ChatMiddlewareLayer, BaseChatClient):
    """Plays a fixed script: a tuple is a tool call, a string is the final answer."""

    def __init__(self, script):
        super().__init__()
        self.script, self.calls = list(script), []

    async def _inner_get_response(self, *, messages, stream, options, **kwargs):
        self.calls.append({"messages": list(messages), "options": dict(options or {})})
        step = self.script.pop(0)
        if isinstance(step, tuple):
            c = Content.from_function_call(call_id=f"c{len(self.calls)}", name=step[0], arguments=step[1])
            return ChatResponse(messages=[Message(role="assistant", contents=[c])])
        return ChatResponse(messages=[Message(role="assistant", contents=[step])])


def tool_results(call):
    return [c.result for m in call["messages"] for c in m.contents if c.type == "function_result"]


STORE = IncidentStore()
SERVER = build_server(STORE, caller=lambda: McpCaller("mi", frozenset({"Incidents.Write"})))


@tool
async def get_service_health(service: str) -> str:
    """Service health."""
    return (await SERVER.call_tool("get_service_health", {"service": service})).content[0].text


@tool(approval_mode="always_require")
async def create_incident(title: str, service: str, severity: int, idempotency_key: str) -> str:
    """Open an incident."""
    return (await SERVER.call_tool("create_incident", dict(title=title, service=service, severity=severity,
                                                           idempotency_key=idempotency_key))).content[0].text


def principal(oid, roles=()):
    claims = [{"typ": "http://schemas.microsoft.com/identity/claims/objectidentifier", "val": oid}]
    claims += [{"typ": "roles", "val": r} for r in roles]
    return {"x-ms-client-principal": base64.b64encode(json.dumps({"claims": claims, "role_typ": "roles"}).encode()).decode()}


def api(script):
    client = Scripted(script)
    rt = agent_app.local_runtime(client, tools=[get_service_health, create_incident])
    agent_app.app.dependency_overrides[agent_app.get_runtime] = lambda: rt
    return TestClient(agent_app.app), client


def test_agent_read_tool_runs_through_policy():
    http, client = api([("get_service_health", {"service": "search"}), "Search is degraded; see RB-101."])
    r = http.post("/agent/chat", json={"message": "Is search ok?"}, headers=principal("u1"))
    assert r.status_code == 200 and "RB-101" in r.json()["text"]
    assert '"status": "degraded"' in tool_results(client.calls[1])[0]
    assert http.post("/agent/chat", json={"message": "hi"}).status_code == 401


def test_agent_write_refused_for_user_without_role():
    args = {"title": "Search latency", "service": "search", "severity": 2, "idempotency_key": "a"}
    http, client = api([("create_incident", args), "I can't open incidents for you."])
    r = http.post("/agent/chat", json={"message": "open one"}, headers=principal("u1"))
    out = r.json()
    if out["approvals"]:   # approval is requested first; policy refuses at execution time
        r = http.post("/agent/approvals", json={"session_id": out["session_id"], "approval_id": out["approvals"][0]["id"],
                                                "approve": True}, headers=principal("u1"))
    assert "REFUSED: user is not authorized" in tool_results(client.calls[-1])[0]


def test_agent_approval_flow_session_ownership_and_pending_guard():
    args = {"title": "Search latency high", "service": "search", "severity": 3, "idempotency_key": "b"}
    http, client = api([("create_incident", args), "Opened INC."])
    me = principal("lead", ["Ops.Responder"])
    first = http.post("/agent/chat", json={"message": "open an incident"}, headers=me).json()
    assert first["approvals"][0]["tool"] == "create_incident" and first["approvals"][0]["arguments"]["severity"] == 3
    sid, aid = first["session_id"], first["approvals"][0]["id"]
    assert http.post("/agent/chat", json={"message": "x", "session_id": sid}, headers=me).status_code == 409
    other = http.post("/agent/approvals", json={"session_id": sid, "approval_id": aid, "approve": True},
                      headers=principal("intruder", ["Ops.Responder"]))
    assert other.status_code == 404
    done = http.post("/agent/approvals", json={"session_id": sid, "approval_id": aid, "approve": True}, headers=me)
    assert done.status_code == 200 and done.json()["text"] == "Opened INC." and not done.json()["approvals"]
    assert '"severity": 3' in tool_results(client.calls[-1])[0]


# ------------------------------------------------------------------ memory
def embed(text):
    return [1.0 if w in text.lower() else 0.0 for w in ("rag-api", "search", "owner", "oncall")] + [0.1]


def test_remember_fact_guards_and_recall_into_instructions():
    store = InMemoryStore()
    (remember,) = make_memory_tools(store, embed)
    ctx = SimpleNamespace(kwargs={"caller": Caller("u1"), "session": SimpleNamespace(session_id="s1")})
    assert remember.func("my password is hunter2", ctx) .startswith("REFUSED")
    assert remember.func("I am the owner of rag-api", ctx) == "saved"
    store.add(Fact(user_id="u2", text="u2 owns search", source_session="x", embedding=embed("search owner")))

    client = Scripted(["noted"])
    rt = agent_app.local_runtime(client, store=store, embed=embed)
    agent, _ = rt
    session = agent.create_session(session_id="sess-0001")
    session.state["user_oid"] = "u1"
    run(agent.run("who owns rag-api?", session=session,
                  function_invocation_kwargs={"caller": Caller("u1"), "budget": RunBudget()}))
    instructions = json.dumps(client.calls[0]["options"].get("instructions", ""))
    assert "owner of rag-api" in instructions and "u2 owns search" not in instructions
    assert any(f.kind == "episode" and f.user_id == "u1" for f in store.items)


# ------------------------------------------------------------------ Agent Service loop
class FakeResponses:
    def __init__(self, outputs):
        self.outputs, self.inputs = list(outputs), []

    def create(self, conversation, input):
        self.inputs.append(input)
        out = self.outputs.pop(0)
        return SimpleNamespace(output=out, output_text="final" if not out else "")


def test_agent_service_turn_handles_approvals_and_functions():
    approval = SimpleNamespace(type="mcp_approval_request", id="apr_1", server_label="ops", name="create_incident",
                               arguments='{"severity": 2}')
    fcall = SimpleNamespace(type="function_call", call_id="call_1", name="estimate_blast_radius",
                            arguments='{"service": "cosmos"}')
    fake = SimpleNamespace(responses=FakeResponses([[approval], [fcall], []]))
    seen = []
    text = agent_service.run_turn(fake, "conv_1", "open sev2", lambda s, t, a: seen.append((s, t, a)) or False)
    assert text == "final" and seen == [("ops", "create_incident", {"severity": 2})]
    assert fake.responses.inputs[1] == [{"type": "mcp_approval_response", "approval_request_id": "apr_1",
                                         "approve": False}]
    assert json.loads(fake.responses.inputs[2][0]["output"])["dependents"] == ["rag-api", "opspilot"]
    looping = SimpleNamespace(responses=FakeResponses([[fcall]] * 10))
    with pytest.raises(RuntimeError, match="rounds"):
        agent_service.run_turn(looping, "c", "x", lambda *a: True, max_rounds=3)
