#!/usr/bin/env bash
# Project 3: train and deploy the risk model to an Azure ML managed online endpoint,
# deploy the claims platform, grant scoring rights, and publish the functions.
set -euo pipefail
set -a; source ch04_foundations/.env.lab; set +a
: "${RG:?}" "${FOUNDRY_RESOURCE:?}" "${AML_WORKSPACE:?Azure ML workspace (Chapter 12)}"

# 1. Risk model: train, then endpoint (Entra auth) and a deployment with two instances
python -m ch11_multiagent.claims.risk_model.train --out outputs
az ml online-endpoint create -g "$RG" -w "$AML_WORKSPACE" -f ch11_multiagent/claims/risk_model/endpoint.yml
az ml online-deployment create -g "$RG" -w "$AML_WORKSPACE" -f ch11_multiagent/claims/risk_model/deployment.yml \
  --all-traffic
SCORING_URI=$(az ml online-endpoint show -g "$RG" -w "$AML_WORKSPACE" -n claims-risk --query scoring_uri -o tsv)

# 2. Review API registration with approver roles
APP=$(az ad app list --display-name claims-review --query "[0].appId" -o tsv)
if [[ -z "$APP" ]]; then
  python - > /tmp/claims-roles.json <<'PY'
import json, uuid
roles = [("Claims.Approver", "Approve claims up to the senior threshold", ["User"]),
         ("Claims.SeniorApprover", "Approve claims of any amount", ["User"]),
         ("Claims.StatusReader", "Read claim status (integrations)", ["Application"])]
print(json.dumps([{"allowedMemberTypes": t, "description": d, "displayName": v, "isEnabled": True,
                   "value": v, "id": str(uuid.uuid4())} for v, d, t in roles]))
PY
  APP=$(az ad app create --display-name claims-review --sign-in-audience AzureADMyOrg \
    --app-roles @/tmp/claims-roles.json --query appId -o tsv)
  az ad app update --id "$APP" --identifier-uris "api://$APP"
  az ad sp create --id "$APP" >/dev/null
fi

# 3. Platform
OUT=$(az deployment group create -g "$RG" -n project3 -f ch11_multiagent/claims/infra/main.bicep \
  -p foundryName="$FOUNDRY_RESOURCE" riskScoringUri="$SCORING_URI" reviewApiClientId="$APP" \
  --query properties.outputs -o json)
FUNC=$(echo "$OUT" | python -c "import sys,json;print(json.load(sys.stdin)['functionApp']['value'])")
FUNC_PRINCIPAL=$(az identity show -g "$RG" -n id-claims-func --query principalId -o tsv)

# 4. Least-privilege scoring role (data action only) for the function's identity
cat > /tmp/score-role.json <<JSON
{ "Name": "Online endpoint scorer ($RG)", "IsCustom": true,
  "Description": "Can score against online endpoints.",
  "Actions": [ "Microsoft.MachineLearningServices/workspaces/onlineEndpoints/*/action" ],
  "AssignableScopes": [ "/subscriptions/$(az account show --query id -o tsv)/resourceGroups/$RG" ] }
JSON
az role definition create --role-definition @/tmp/score-role.json >/dev/null 2>&1 || true
WS_ID=$(az ml workspace show -g "$RG" -n "$AML_WORKSPACE" --query id -o tsv)
az role assignment create --assignee-object-id "$FUNC_PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role "Online endpoint scorer ($RG)" --scope "$WS_ID/onlineEndpoints/claims-risk"

# 5. Package and publish the functions (remote build installs requirements)
ch11_multiagent/claims/functions/build.sh
(cd ch11_multiagent/claims/functions/dist && func azure functionapp publish "$FUNC" --python)
