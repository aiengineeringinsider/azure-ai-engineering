#!/usr/bin/env bash
# Provision a complete, keyless dev environment for the book's labs.
#   ./provision.sh            create everything (idempotent: safe to re-run)
#   source .env.lab           load the names it wrote
# Teardown: ./teardown.sh
set -euo pipefail

# ---------------------------------------------------------------- parameters
LOCATION=${LOCATION:-eastus2}
ENV=${ENV:-dev}
OWNER=${OWNER:-$(az ad signed-in-user show --query userPrincipalName -o tsv)}
EXPIRES=${EXPIRES:-$(date -u -d "+14 days" +%Y-%m-%d 2>/dev/null || date -u -v+14d +%Y-%m-%d)}
SUFFIX=${SUFFIX:-$(echo -n "$OWNER$ENV" | sha1sum | cut -c1-5)}   # stable, unique-ish

RG="rg-aibook-${ENV}"
LAW="log-aibook-${ENV}"
APPI="appi-aibook-${ENV}"
ST="staibook${ENV}${SUFFIX}"            # 3-24 lowercase letters and digits, global
KV="kv-aibook-${ENV}-${SUFFIX}"         # 3-24 chars, global
FOUNDRY="aif-aibook-${ENV}-${SUFFIX}"   # also the custom subdomain, global
PROJECT="lab"
CHAT_MODEL=${CHAT_MODEL:-gpt-5-mini}
EMBED_MODEL=${EMBED_MODEL:-text-embedding-3-large}
TAGS=(owner="$OWNER" purpose=aibook-labs env="$ENV" expiresOn="$EXPIRES")

az config set extension.use_dynamic_install=yes_without_prompt --only-show-errors >/dev/null
ME=$(az ad signed-in-user show --query id -o tsv)

# ---------------------------------------------------------------- resource group
az group create -n "$RG" -l "$LOCATION" --tags "${TAGS[@]}" -o none

# ---------------------------------------------------------------- monitoring
az monitor log-analytics workspace create -g "$RG" -n "$LAW" -l "$LOCATION" \
  --retention-time 30 --tags "${TAGS[@]}" -o none
LAW_ID=$(az monitor log-analytics workspace show -g "$RG" -n "$LAW" --query id -o tsv)
az monitor app-insights component create -g "$RG" -a "$APPI" -l "$LOCATION" \
  --workspace "$LAW_ID" --kind web --application-type web --tags "${TAGS[@]}" -o none

# ---------------------------------------------------------------- storage (no shared keys)
az storage account create -g "$RG" -n "$ST" -l "$LOCATION" --sku Standard_LRS \
  --kind StorageV2 --min-tls-version TLS1_2 --allow-blob-public-access false \
  --allow-shared-key-access false --tags "${TAGS[@]}" -o none
ST_ID=$(az storage account show -g "$RG" -n "$ST" --query id -o tsv)

# ---------------------------------------------------------------- key vault (RBAC mode)
az keyvault create -g "$RG" -n "$KV" -l "$LOCATION" --enable-rbac-authorization true \
  --retention-days 7 --tags "${TAGS[@]}" -o none
KV_ID=$(az keyvault show -g "$RG" -n "$KV" --query id -o tsv)

# ---------------------------------------------------------------- Microsoft Foundry
az cognitiveservices account create -g "$RG" -n "$FOUNDRY" -l "$LOCATION" \
  --kind AIServices --sku S0 --custom-domain "$FOUNDRY" --assign-identity \
  --allow-project-management true --tags "${TAGS[@]}" -o none
az cognitiveservices account project create -g "$RG" --name "$FOUNDRY" \
  --project-name "$PROJECT" --location "$LOCATION" -o none
FOUNDRY_ID=$(az cognitiveservices account show -g "$RG" -n "$FOUNDRY" --query id -o tsv)

# Model versions change: look up the newest version available in this region.
latest_version() {
  az cognitiveservices account list-models -g "$RG" -n "$FOUNDRY" \
    --query "[?name=='$1'].version | sort(@) | [-1]" -o tsv
}
az cognitiveservices account deployment create -g "$RG" -n "$FOUNDRY" \
  --deployment-name "$CHAT_MODEL" --model-name "$CHAT_MODEL" \
  --model-version "$(latest_version "$CHAT_MODEL")" --model-format OpenAI \
  --sku-name GlobalStandard --sku-capacity 10 -o none
az cognitiveservices account deployment create -g "$RG" -n "$FOUNDRY" \
  --deployment-name "$EMBED_MODEL" --model-name "$EMBED_MODEL" \
  --model-version "$(latest_version "$EMBED_MODEL")" --model-format OpenAI \
  --sku-name Standard --sku-capacity 10 -o none

# ---------------------------------------------------------------- data-plane roles for you
assign() {  # role, scope
  az role assignment create --assignee-object-id "$ME" --assignee-principal-type User \
    --role "$1" --scope "$2" -o none
}
assign "Cognitive Services OpenAI User" "$FOUNDRY_ID"
assign "Foundry User"                   "$FOUNDRY_ID"
assign "Storage Blob Data Contributor"  "$ST_ID"
assign "Key Vault Secrets Officer"      "$KV_ID"

# ---------------------------------------------------------------- write names for the labs
cat > .env.lab <<ENVEOF
RG=$RG
LOCATION=$LOCATION
FOUNDRY_RESOURCE=$FOUNDRY
FOUNDRY_PROJECT=$PROJECT
CHAT_DEPLOYMENT=$CHAT_MODEL
EMBED_DEPLOYMENT=$EMBED_MODEL
STORAGE_ACCOUNT_URL=https://$ST.blob.core.windows.net
KEY_VAULT_URL=https://$KV.vault.azure.net
APPLICATIONINSIGHTS_CONNECTION_STRING=$(az monitor app-insights component show -g "$RG" -a "$APPI" --query connectionString -o tsv)
ENVEOF
echo "Provisioned $RG (expires $EXPIRES). Names written to .env.lab"
