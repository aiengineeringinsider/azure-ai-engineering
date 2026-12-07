"""The same assistant as a Foundry Agent Service prompt agent.

The agent definition (model, instructions, tools) is versioned in the Foundry project;
conversations and tool-call state live in the service. Our code keeps only what the
service cannot know: approval decisions and local function tools.

    python -m ch10_agents.agent_service deploy      # create a new agent version
    python -m ch10_agents.agent_service chat "Is search healthy?"
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

from azure.ai.projects.models import (FunctionTool, MCPTool, MCPToolFilter, MCPToolRequireApproval,
                                      PromptAgentDefinition)

from ch10_agents.agent_app import INSTRUCTIONS

AGENT_NAME = "opspilot"

# A local function tool: the service returns a function_call item, we execute it.
ESTIMATE_TOOL = FunctionTool(
    name="estimate_blast_radius",
    description="Estimate the number of dependent services affected if a service is degraded.",
    parameters={"type": "object", "additionalProperties": False, "required": ["service"],
                "properties": {"service": {"type": "string", "enum": ["search", "openai", "cosmos", "rag-api"]}}},
    strict=True,
)

DEPENDENTS = {"search": ["rag-api"], "openai": ["rag-api", "opspilot"], "cosmos": ["rag-api", "opspilot"],
              "rag-api": []}


def estimate_blast_radius(service: str) -> dict:
    return {"service": service, "dependents": DEPENDENTS.get(service, [])}


LOCAL_FUNCTIONS: dict[str, Callable[..., Any]] = {"estimate_blast_radius": estimate_blast_radius}


def definition(model: str, mcp_url: str, connection_name: str) -> PromptAgentDefinition:
    mcp = MCPTool(
        server_label="ops",
        server_url=mcp_url,
        project_connection_id=connection_name,          # Entra auth configured on the connection
        allowed_tools=["search_runbooks", "get_service_health", "create_incident"],
        require_approval=MCPToolRequireApproval(                  # default is "always"
            always=MCPToolFilter(tool_names=["create_incident"]),
            never=MCPToolFilter(tool_names=["search_runbooks", "get_service_health"])),
    )
    return PromptAgentDefinition(model=model, instructions=INSTRUCTIONS, tools=[mcp, ESTIMATE_TOOL])


def deploy(project, model: str, mcp_url: str, connection_name: str):
    """Each call creates an immutable new version; roll back by pinning an older version."""
    return project.agents.create_version(
        agent_name=AGENT_NAME, definition=definition(model, mcp_url, connection_name),
        description="OpsPilot: platform operations assistant (Chapter 10)",
        metadata={"prompt_version": "ops-p2", "git_sha": "local"})


Approver = Callable[[str, str, dict], bool]       # (server_label, tool, args) -> approve?


def run_turn(openai, conversation_id: str, user_text: str, approve: Approver, *, max_rounds: int = 6) -> str:
    """One user turn: send the message, then satisfy MCP approval requests and local
    function calls until the agent produces a final answer (or the round limit hits)."""
    response = openai.responses.create(conversation=conversation_id, input=user_text)
    for _ in range(max_rounds):
        follow_up: list[dict] = []
        for item in response.output:
            if item.type == "mcp_approval_request":
                args = json.loads(item.arguments or "{}") if isinstance(item.arguments, str) else (item.arguments or {})
                follow_up.append({"type": "mcp_approval_response", "approval_request_id": item.id,
                                  "approve": bool(approve(item.server_label, item.name, args))})
            elif item.type == "function_call":
                fn = LOCAL_FUNCTIONS.get(item.name)
                try:
                    result = fn(**json.loads(item.arguments)) if fn else {"error": f"unknown function {item.name}"}
                except Exception as exc:                       # report, do not crash the turn
                    result = {"error": f"{type(exc).__name__}: {exc}"}
                follow_up.append({"type": "function_call_output", "call_id": item.call_id,
                                  "output": json.dumps(result)})
        if not follow_up:
            return response.output_text
        response = openai.responses.create(conversation=conversation_id, input=follow_up)
    raise RuntimeError(f"agent did not finish within {max_rounds} rounds")


def console_approver(server: str, tool: str, args: dict) -> bool:
    print(f"\nApprove {server}.{tool}({json.dumps(args)})? [y/N] ", end="", flush=True)
    return sys.stdin.readline().strip().lower() == "y"


def main(argv: list[str]) -> None:
    import os

    from azure.ai.projects import AIProjectClient

    from common.clients import credential
    from common.settings import get_settings

    s = get_settings()
    with AIProjectClient(endpoint=s.project_endpoint, credential=credential()) as project:
        if argv[:1] == ["deploy"]:
            v = deploy(project, s.chat_deployment, os.environ["OPS_MCP_URL"], os.environ["OPS_MCP_CONNECTION"])
            print(f"deployed {v.name} version {v.version}")
            return
        with project.get_openai_client(agent_name=AGENT_NAME) as openai:
            conv = openai.conversations.create(metadata={"channel": "cli"})
            print(run_turn(openai, conv.id, " ".join(argv[1:]) or "Is search healthy?", console_approver))


if __name__ == "__main__":
    main(sys.argv[1:])
