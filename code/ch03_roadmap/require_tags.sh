#!/usr/bin/env bash
# Deny resource groups that lack the three tags the book's teardown relies on.
set -euo pipefail
SUB_SCOPE="/subscriptions/$(az account show --query id -o tsv)"
DEF=$(az policy definition list \
  --query "[?displayName=='Require a tag on resource groups'].name | [0]" -o tsv)

for TAG in owner purpose expiresOn; do
  az policy assignment create \
    --name "require-rg-tag-${TAG}" \
    --display-name "Require tag '${TAG}' on resource groups" \
    --policy "$DEF" --scope "$SUB_SCOPE" \
    --params "{\"tagName\": {\"value\": \"${TAG}\"}}"
done
