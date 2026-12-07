#!/usr/bin/env bash
# Project 1: register the API in Entra ID, deploy the platform, build and roll out the image,
# load the sample documents, and run the evaluation gate. Run from code/.
set -euo pipefail
set -a; source ch04_foundations/.env.lab; set +a
: "${ACR:?}" "${ALERT_EMAIL:?}"
VERSION=${1:-1.0.0}

# 1. App registration for the API: groups in tokens, an app ID URI, one delegated scope
APP_ID=$(az ad app list --display-name rag-chatbot-api --query "[0].appId" -o tsv)
if [[ -z "$APP_ID" ]]; then
  APP_ID=$(az ad app create --display-name rag-chatbot-api --sign-in-audience AzureADMyOrg \
    --query appId -o tsv)
  az ad app update --id "$APP_ID" --identifier-uris "api://$APP_ID" \
    --set groupMembershipClaims=SecurityGroup          # object IDs of security groups in tokens
fi

# 2. Image
az acr build -r "$ACR" -t "rag-chatbot:$VERSION" --build-arg APP_VERSION="$VERSION" -f ch09_rag/Dockerfile .

# 3. Platform (Search, Cosmos DB, identity + roles, Container App with Entra auth, alerts)
OUT=$(az deployment group create -g "$RG" -n project1 -f ch09_rag/infra/main.bicep \
  -p foundryName="$FOUNDRY_RESOURCE" acrName="$ACR" image="$ACR.azurecr.io/rag-chatbot:$VERSION" \
     apiClientId="$APP_ID" alertEmail="$ALERT_EMAIL" --query properties.outputs -o json)
export SEARCH_ENDPOINT=$(echo "$OUT" | python -c "import sys,json;print(json.load(sys.stdin)['searchEndpoint']['value'])")

# 4. Index + content (Chapter 8 pipeline), then the evaluation gate
python -m ch08_ingestion.index_schema
python -m ch09_rag.evaluation.run_eval --data ch09_rag/evaluation/golden.jsonl \
  --thresholds ch09_rag/evaluation/thresholds.json --out eval-report.json
