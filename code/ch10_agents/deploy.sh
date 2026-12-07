#!/usr/bin/env bash
# Chapter 10 lab: register both APIs in Entra ID, build the image, deploy ops-mcp and
# OpsPilot, let the agent's identity call ops-mcp, and publish the Agent Service variant.
# Run from code/ after Chapters 6 and 7 (environment, registry, Foundry project).
set -euo pipefail
set -a; source ch04_foundations/.env.lab; set +a
: "${ACR:?set ACR}" "${RG:?}" "${FOUNDRY_RESOURCE:?}" "${FOUNDRY_PROJECT:?}"
VERSION=${1:-1.0.0}

new_role() {  # value displayName -> app role JSON for applications that call the API
  printf '[{"allowedMemberTypes":["%s"],"description":"%s","displayName":"%s","isEnabled":true,"value":"%s","id":"%s"}]' \
    "$3" "$2" "$2" "$1" "$(python -c 'import uuid;print(uuid.uuid4())')"
}

# 1. ops-mcp registration: an application role that the agent's managed identity receives
MCP_APP=$(az ad app list --display-name ops-mcp --query "[0].appId" -o tsv)
if [[ -z "$MCP_APP" ]]; then
  new_role Incidents.Write "Create incidents" Application > /tmp/mcp-roles.json
  MCP_APP=$(az ad app create --display-name ops-mcp --sign-in-audience AzureADMyOrg \
    --app-roles @/tmp/mcp-roles.json --query appId -o tsv)
  az ad app update --id "$MCP_APP" --identifier-uris "api://$MCP_APP"
  az ad sp create --id "$MCP_APP" >/dev/null
fi
MCP_AUDIENCE="api://$MCP_APP"

# 2. OpsPilot registration: users sign in; responders get the Ops.Responder role
AGENT_APP=$(az ad app list --display-name opspilot-api --query "[0].appId" -o tsv)
if [[ -z "$AGENT_APP" ]]; then
  new_role Ops.Responder "Incident responder" User > /tmp/agent-roles.json
  AGENT_APP=$(az ad app create --display-name opspilot-api --sign-in-audience AzureADMyOrg \
    --app-roles @/tmp/agent-roles.json --query appId -o tsv)
  az ad app update --id "$AGENT_APP" --identifier-uris "api://$AGENT_APP"
  az ad sp create --id "$AGENT_APP" >/dev/null
fi

# 3. Role GUIDs are looked up by name rather than hard-coded (Foundry roles were renamed)
FOUNDRY_USER_ROLE=$(az role definition list --name "Foundry User" --query "[0].name" -o tsv)
[[ -n "$FOUNDRY_USER_ROLE" ]] || FOUNDRY_USER_ROLE=$(az role definition list --name "Azure AI User" --query "[0].name" -o tsv)

# 4. Image and platform
az acr build -r "$ACR" -t "opspilot:$VERSION" --build-arg APP_VERSION="$VERSION" -f ch10_agents/Dockerfile .
IMAGE="$ACR.azurecr.io/opspilot:$VERSION"
OUT=$(az deployment group create -g "$RG" -n ch10-agent -f ch10_agents/infra/main.bicep \
  -p foundryName="$FOUNDRY_RESOURCE" foundryProject="$FOUNDRY_PROJECT" acrName="$ACR" \
     agentImage="$IMAGE" mcpImage="$IMAGE" agentApiClientId="$AGENT_APP" \
     mcpAudience="$MCP_AUDIENCE" foundryUserRoleId="$FOUNDRY_USER_ROLE" \
  --query properties.outputs -o json)
out() { echo "$OUT" | python -c "import sys,json;print(json.load(sys.stdin)['$1']['value'])"; }
AGENT_PRINCIPAL=$(out agentPrincipalId); MCP_URL=$(out mcpUrl)

# 5. Give the agent's managed identity the Incidents.Write app role on ops-mcp (Graph API)
MCP_SP=$(az ad sp show --id "$MCP_APP" --query id -o tsv)
ROLE_ID=$(az ad sp show --id "$MCP_APP" --query "appRoles[?value=='Incidents.Write'].id | [0]" -o tsv)
az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$AGENT_PRINCIPAL/appRoleAssignments" \
  --body "{\"principalId\":\"$AGENT_PRINCIPAL\",\"resourceId\":\"$MCP_SP\",\"appRoleId\":\"$ROLE_ID\"}" \
  >/dev/null || echo "app role already assigned"

# 6. Agent Service variant: a project connection that authenticates with the project's
#    managed identity, then a new agent version that uses it
azd ai project set "https://$FOUNDRY_RESOURCE.services.ai.azure.com/api/projects/$FOUNDRY_PROJECT"
azd ai connection create ops-mcp --kind remote-tool --target "$MCP_URL" \
  --auth-type project-managed-identity --audience "$MCP_AUDIENCE" || true
OPS_MCP_URL="$MCP_URL" OPS_MCP_CONNECTION=ops-mcp python -m ch10_agents.agent_service deploy

echo "OpsPilot: $(out agentUrl)   ops-mcp: $MCP_URL"
echo "Assign Ops.Responder to responders in Entra ID > Enterprise applications > opspilot-api."
echo "Grant the Foundry project's managed identity Incidents.Write on ops-mcp the same way as step 5."
