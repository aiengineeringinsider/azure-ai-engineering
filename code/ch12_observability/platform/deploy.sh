#!/usr/bin/env bash
# Project 5: deploy the observability platform, then the nightly evaluation job.
set -euo pipefail
set -a; source ch04_foundations/.env.lab; set +a
: "${ACR:?}" "${RG:?}" "${FOUNDRY_RESOURCE:?}" "${FOUNDRY_PROJECT:?}" "${ALERT_EMAIL:?}"
: "${RAG_API_URL:?Project 1 API URL}" "${RAG_API_APP_ID:?Project 1 API app registration}"
VERSION=${1:-1.0.0}

ROLE=$(az role definition list --name "Foundry User" --query "[0].name" -o tsv)
[[ -n "$ROLE" ]] || ROLE=$(az role definition list --name "Azure AI User" --query "[0].name" -o tsv)

az acr build -r "$ACR" -t "evalplatform:$VERSION" -f ch12_observability/platform/Dockerfile .
OUT=$(az deployment group create -g "$RG" -n project5 -f ch12_observability/platform/infra/main.bicep \
  -p foundryName="$FOUNDRY_RESOURCE" foundryProject="$FOUNDRY_PROJECT" acrName="$ACR" \
     image="$ACR.azurecr.io/evalplatform:$VERSION" alertEmail="$ALERT_EMAIL" \
     ragApiUrl="$RAG_API_URL" ragApiScope="api://$RAG_API_APP_ID/.default" foundryUserRoleId="$ROLE" \
  --query properties.outputs -o json)
CONN=$(jq -r .appInsightsConnectionString.value <<<"$OUT")
JOB_CLIENT=$(jq -r .evalJobIdentityClientId.value <<<"$OUT")

# Every AI service sends telemetry to this Application Insights resource. Each app's
# identity needs Monitoring Metrics Publisher on it because local auth is disabled.
for APPNAME in ca-rag-api ca-opspilot ca-research-api; do
  az containerapp show -g "$RG" -n "$APPNAME" >/dev/null 2>&1 || continue
  az containerapp update -g "$RG" -n "$APPNAME" --set-env-vars APPLICATIONINSIGHTS_CONNECTION_STRING="$CONN" >/dev/null
done

# The golden set is security-trimmed (Project 1): the job identity must be a member of the
# same test groups as the golden questions, and nothing more.
JOB_SP=$(az ad sp show --id "$JOB_CLIENT" --query id -o tsv)
az ad group member add --group "eval-hr-all" --member-id "$JOB_SP" 2>/dev/null || true

# Production quality signal for the Foundry agent (sampled, rate-limited).
python -m ch12_observability.platform.continuous opspilot-agent

# Run the job once now instead of waiting for the schedule, then read the report.
az containerapp job start -g "$RG" -n job-eval-nightly
echo "Workbook: Azure portal > Monitor > Workbooks > 'AI platform health'"
