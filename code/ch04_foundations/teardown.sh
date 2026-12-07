#!/usr/bin/env bash
# Delete the lab environment and purge soft-deleted names so the next
# ./provision.sh can reuse them.
set -euo pipefail
source .env.lab
KV=${KEY_VAULT_URL#https://}; KV=${KV%%.vault.azure.net}

az group delete -n "$RG" --yes            # waits; use --no-wait in automation
az keyvault purge -n "$KV" --location "$LOCATION" || true
az cognitiveservices account purge -g "$RG" -n "$FOUNDRY_RESOURCE" -l "$LOCATION" || true
rm -f .env.lab
echo "Removed $RG and purged soft-deleted resources."
