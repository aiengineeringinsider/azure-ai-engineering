#!/usr/bin/env bash
# Chapter 6 lab: build in ACR, deploy to Container Apps, then ship v2 as a canary revision.
# Prerequisites: Chapter 4 resources (.env.lab), an AI Search service and a Service Bus namespace.
set -euo pipefail
cd "$(dirname "$0")/../.."                       # build context = code/
source ch04_foundations/.env.lab                 # RG, LOCATION, FOUNDRY_RESOURCE, ...
: "${SEARCH_NAME:?}" "${SB_NAMESPACE:?}"
ACR=${ACR:-acr${RG//[^a-z0-9]/}}
VERSION=${1:-1.0.0}

# 1. Registry: Standard SKU, no admin user (pulls use managed identity)
az acr show -n "$ACR" >/dev/null 2>&1 || \
  az acr create -g "$RG" -n "$ACR" --sku Standard --admin-enabled false -o none

# 2. Build in the cloud (no local Docker needed); tag with an immutable version
az acr build -r "$ACR" -t "rag-api:$VERSION" --build-arg APP_VERSION="$VERSION" \
  -f ch06_containers/Dockerfile .
DIGEST=$(az acr repository show -n "$ACR" --image "rag-api:$VERSION" --query digest -o tsv)
IMAGE="$ACR.azurecr.io/rag-api@$DIGEST"          # deploy by digest: what you tested is what runs

# 3. Infrastructure + first revision
az deployment group create -g "$RG" -n "ch06-$VERSION" -f ch06_containers/aca/main.bicep \
  -p acrName="$ACR" image="$IMAGE" appVersion="$VERSION" foundryName="$FOUNDRY_RESOURCE" \
     searchName="$SEARCH_NAME" serviceBusNamespace="$SB_NAMESPACE" -o none

FQDN=$(az containerapp show -g "$RG" -n ca-rag-api --query properties.configuration.ingress.fqdn -o tsv)
curl -fsS "https://$FQDN/readyz"; echo
curl -fsS "https://$FQDN/ask" -H 'content-type: application/json' \
  -d '{"question":"What is our parental leave policy?"}' | python -m json.tool
