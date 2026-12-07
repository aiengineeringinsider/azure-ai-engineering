#!/usr/bin/env bash
# Chapter 14: deploy the zero-trust landing zone, platform policies, and security plans.
# Usage: PREFIX=rsch RG=rg-research-prod LA_ID=<workspace id> ./deploy.sh
set -euo pipefail
: "${PREFIX:?}" "${RG:?}" "${LA_ID:?}"
LOCATION=${LOCATION:-swedencentral}
SUB=$(az account show --query id -o tsv)

# 1. Platform policies (subscription scope). Look the built-in up by name: IDs are not guessable.
MODELS_POLICY=$(az policy definition list \
  --query "[?displayName=='Foundry model deployments should only use approved models'].id | [0]" -o tsv)
az deployment sub create -l "$LOCATION" -f policy.bicep -p approvedModelsPolicyId="$MODELS_POLICY" effect=Deny -o none

# 2. Private Foundry, agent subnet, DNS, diagnostics, and the immutable audit container.
az group create -n "$RG" -l "$LOCATION" -o none
OUT=$(az deployment group create -g "$RG" -f network.bicep -p prefix="$PREFIX" logAnalyticsId="$LA_ID" \
  --query properties.outputs -o json)
AUDIT=$(jq -r .auditAccount.value <<<"$OUT")

# 3. Lock the audit retention policy. After this, nobody (including you) can shorten it
#    or delete the container until every blob has expired. Do it after a test period.
if [[ "${LOCK_AUDIT:-no}" == "yes" ]]; then
  ETAG=$(az storage container immutability-policy show -g "$RG" --account-name "$AUDIT" -c audit --query etag -o tsv)
  az storage container immutability-policy lock -g "$RG" --account-name "$AUDIT" -c audit --if-match "$ETAG" -o none
fi

# 4. Defender plans: AI services (prompt and agent threat detection), containers, storage.
for plan in AI Containers StorageAccounts; do
  az security pricing create -n "$plan" --tier Standard -o none
done

# 5. The worker's identity writes audit records; nothing else may.
WORKER_PRINCIPAL=${WORKER_PRINCIPAL:-}
if [[ -n "$WORKER_PRINCIPAL" ]]; then
  az role assignment create --assignee-object-id "$WORKER_PRINCIPAL" --assignee-principal-type ServicePrincipal \
    --role "Storage Blob Data Contributor" \
    --scope "/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Storage/storageAccounts/$AUDIT/blobServices/default/containers/audit" -o none
fi
echo "Foundry: $(jq -r .foundryEndpoint.value <<<"$OUT")  audit account: $AUDIT"
