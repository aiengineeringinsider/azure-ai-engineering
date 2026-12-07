"""ops-mcp: an MCP server exposing platform-operations tools to agents.

Three tools with different risk levels:
  search_runbooks     read-only   any authenticated caller
  get_service_health  read-only   any authenticated caller
  create_incident     write       caller must hold the Incidents.Write app role

Run locally (no auth):   OPS_MCP_AUTH=off python -m ch10_agents.mcp_server.server
In Azure the server runs on Container Apps and validates Entra tokens.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError   # anticipated failure: sent to the client as is_error
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from ch10_agents.mcp_server.auth import EntraTokenVerifier, entra_key_resolver
from ch10_agents.ops_data import RUNBOOKS, SERVICES, IncidentStore

WRITE_ROLE = "Incidents.Write"


@dataclass(frozen=True)
class Caller:
    oid: str
    roles: frozenset[str]


def current_caller() -> Caller:
    """Identity of the caller as validated by the bearer middleware."""
    tok = get_access_token()
    if tok is None:                                   # auth disabled (local dev only)
        return Caller(oid="local-dev", roles=frozenset())
    return Caller(oid=tok.subject or tok.client_id, roles=frozenset(tok.scopes))


def build_server(store: IncidentStore | None = None, *, verifier=None,
                 auth: AuthSettings | None = None, caller=current_caller) -> MCPServer:
    store = store or IncidentStore()
    mcp = MCPServer(
        name="ops-mcp", version="1.0.0",
        instructions="Platform operations tools. Prefer read-only tools; create incidents only "
                     "for confirmed customer impact.",
        token_verifier=verifier, auth=auth)

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def search_runbooks(query: str, service: str | None = None, top: int = 3) -> list[dict]:
        """Find operational runbooks by keywords, optionally for one service
        (search, openai, cosmos, rag-api). Returns id, title, and steps."""
        terms = {t for t in query.lower().split() if len(t) > 2}
        scored = []
        for rb in RUNBOOKS:
            if service and rb["service"] != service:
                continue
            text = f'{rb["title"]} {rb["steps"]} {rb["service"]}'.lower()
            score = sum(t in text for t in terms)
            if score:
                scored.append((score, rb))
        scored.sort(key=lambda s: -s[0])
        return [rb for _, rb in scored[:max(1, min(top, 10))]]

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def get_service_health(service: str) -> dict:
        """Current health of a platform service: status (healthy, degraded, down) and detail."""
        if service not in SERVICES:
            raise ToolError(f"unknown service '{service}'; known: {', '.join(SERVICES)}")
        return {"service": service, **SERVICES[service], "open_incidents": store.list_open(service)}

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True,
                                          read_only_hint=False, open_world_hint=False))
    def create_incident(title: str, service: str, severity: int, idempotency_key: str) -> dict:
        """Open an incident. severity: 1 (outage) to 4 (minor). idempotency_key: a unique
        value per user request so retries never create duplicates. Requires approval."""
        who = caller()
        if WRITE_ROLE not in who.roles:
            raise ToolError(f"caller lacks the {WRITE_ROLE} role")
        if service not in SERVICES:
            raise ToolError(f"unknown service '{service}'")
        if not 1 <= severity <= 4:
            raise ToolError("severity must be 1, 2, 3, or 4")
        if not 5 <= len(title) <= 120:
            raise ToolError("title must be 5-120 characters")
        inc = store.create(title=title, service=service, severity=severity,
                           created_by=who.oid, idempotency_key=idempotency_key)
        return {"id": inc.id, "status": inc.status, "severity": inc.severity}

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(request):   # noqa: ARG001 - probe endpoint, no auth
        from starlette.responses import PlainTextResponse
        return PlainTextResponse("ok")

    return mcp


def from_environment() -> MCPServer:
    if os.getenv("OPS_MCP_AUTH", "on") == "off":
        return build_server()
    tenant = os.environ["AZURE_TENANT_ID"]
    app_id_uri = os.environ["OPS_MCP_AUDIENCE"]          # api://<ops-mcp app id>
    client_id = os.environ.get("OPS_MCP_CLIENT_ID", "")
    public_url = os.environ["OPS_MCP_PUBLIC_URL"]        # https://ops-mcp.<env>.azurecontainerapps.io
    verifier = EntraTokenVerifier(tenant_id=tenant, audiences=[a for a in (app_id_uri, client_id) if a],
                                  resolve_key=entra_key_resolver(tenant))
    auth = AuthSettings(issuer_url=f"https://login.microsoftonline.com/{tenant}/v2.0",
                        resource_server_url=public_url, required_scopes=None,
                        validate_token_resource=False)   # the verifier checks aud itself
    return build_server(verifier=verifier, auth=auth)


def asgi_app(server: MCPServer, public_host: str):
    """Stateless streamable HTTP: any replica can serve any request, so the app
    scales horizontally without sticky sessions. Host-header validation guards
    against DNS-rebinding; only the public host name is accepted."""
    return server.streamable_http_app(
        stateless_http=True, json_response=True, host="0.0.0.0",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[public_host, f"{public_host}:*"], allowed_origins=[]))


def create_app():
    """uvicorn --factory ch10_agents.mcp_server.server:create_app"""
    host = os.getenv("OPS_MCP_PUBLIC_URL", "http://localhost:8000").split("://", 1)[1].rstrip("/")
    return asgi_app(from_environment(), host)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
