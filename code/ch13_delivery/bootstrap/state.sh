#!/usr/bin/env bash
# One-time: Terraform state storage. Entra-only access, versioning, soft delete, and a
# delete lock. Run by the platform team with Owner on the state subscription.
set -euo pipefail
: "${STATE_RG:=rg-tfstate}" "${STATE_SA:?globally unique storage account name}" "${LOCATION:=swedencentral}"

az group create -n "$STATE_RG" -l "$LOCATION" -o none
az storage account create -g "$STATE_RG" -n "$STATE_SA" -l "$LOCATION" --sku Standard_ZRS \
  --kind StorageV2 --min-tls-version TLS1_2 --allow-blob-public-access false \
  --allow-shared-key-access false -o none                    # no keys: pipelines use Entra ID
az storage account blob-service-properties update -g "$STATE_RG" --account-name "$STATE_SA" \
  --enable-versioning true --enable-delete-retention true --delete-retention-days 30 \
  --enable-container-delete-retention true --container-delete-retention-days 30 -o none
az storage container create --account-name "$STATE_SA" -n tfstate --auth-mode login -o none
az lock create -g "$STATE_RG" -n no-delete --lock-type CanNotDelete -o none
echo "State: $STATE_SA/tfstate (blob leases lock each state file during plan and apply)"
