#!/usr/bin/env bash
# Project 2: register the API, build the image, deploy queue + job + API, submit a test run.
set -euo pipefail
set -a; source ch04_foundations/.env.lab; set +a
: "${ACR:?}" "${RG:?}" "${FOUNDRY_RESOURCE:?}" "${FOUNDRY_PROJECT:?}" "${SEARCH_NAME:?Project 1 search service}"
VERSION=${1:-1.0.0}

APP=$(az ad app list --display-name research-api --query "[0].appId" -o tsv)
if [[ -z "$APP" ]]; then
  printf '[{"allowedMemberTypes":["User"],"description":"Review flagged research runs","displayName":"Research reviewer","isEnabled":true,"value":"Research.Reviewer","id":"%s"}]' \
    "$(python -c 'import uuid;print(uuid.uuid4())')" > /tmp/research-roles.json
  APP=$(az ad app create --display-name research-api --sign-in-audience AzureADMyOrg \
    --app-roles @/tmp/research-roles.json --query appId -o tsv)
  az ad app update --id "$APP" --identifier-uris "api://$APP"
  az ad sp create --id "$APP" >/dev/null
fi
ROLE=$(az role definition list --name "Foundry User" --query "[0].name" -o tsv)

az acr build -r "$ACR" -t "research:$VERSION" -f ch11_multiagent/research/Dockerfile .
az deployment group create -g "$RG" -n project2 -f ch11_multiagent/research/infra/main.bicep \
  -p foundryName="$FOUNDRY_RESOURCE" foundryProject="$FOUNDRY_PROJECT" searchName="$SEARCH_NAME" \
     acrName="$ACR" image="$ACR.azurecr.io/research:$VERSION" apiClientId="$APP" foundryUserRoleId="$ROLE" \
  --query properties.outputs.apiUrl.value -o tsv
# Watch executions start as messages arrive:
#   az containerapp job execution list -g $RG -n job-research-worker -o table
