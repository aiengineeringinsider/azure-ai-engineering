#!/usr/bin/env bash
# Ship a new version as a canary: 10% -> 50% -> 100%, or roll back in one command.
set -euo pipefail
RG=${RG:?}; APP=ca-rag-api; NEW=${1:?new version e.g. 1.1.0}; ACR=${ACR:?}

STABLE=$(az containerapp ingress traffic show -g "$RG" -n "$APP" \
  --query "[?weight==\`100\`].revisionName | [0]" -o tsv)

# New revision receives 0% until we decide otherwise
az containerapp update -g "$RG" -n "$APP" --image "$ACR.azurecr.io/rag-api:$NEW" \
  --revision-suffix "${NEW//./-}" --set-env-vars APP_VERSION="$NEW" -o none
CANARY=$(az containerapp show -g "$RG" -n "$APP" --query properties.latestRevisionName -o tsv)
az containerapp ingress traffic set -g "$RG" -n "$APP" \
  --revision-weight "$STABLE=100" "$CANARY=0" -o none

# Labels give each revision a stable URL for smoke tests before any user traffic
az containerapp revision label add -g "$RG" -n "$APP" --label canary --revision "$CANARY" --yes -o none
az containerapp revision label add -g "$RG" -n "$APP" --label stable --revision "$STABLE" --yes -o none

for w in 10 50 100; do
  az containerapp ingress traffic set -g "$RG" -n "$APP" \
    --revision-weight "$STABLE=$((100 - w))" "$CANARY=$w" -o none
  echo "canary at $w%; watching error rate for 10 minutes"; sleep 600
  # A real pipeline queries App Insights here (Chapter 13) and calls rollback on breach
done
az containerapp revision deactivate -g "$RG" -n "$APP" --revision "$STABLE"

# Rollback (run instead of the loop):
#   az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$STABLE=100" "$CANARY=0"
