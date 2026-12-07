#!/usr/bin/env bash
# Section 7.3: inspect models, quota, and create deployments of different types.
set -euo pipefail
source "$(dirname "$0")/../ch04_foundations/.env.lab"   # RG, LOCATION, FOUNDRY_RESOURCE

# Models the resource can deploy in this region (name, version, formats, SKUs)
az cognitiveservices account list-models -g "$RG" -n "$FOUNDRY_RESOURCE" \
  --query "[?model.format=='OpenAI'].{name:name, version:version, skus:join(',', skus[].name)}" -o table | head -n 25

# Quota (TPM) in this region for this subscription: current usage vs limit
az cognitiveservices usage list -l "$LOCATION" \
  --query "[?contains(name.value, 'gpt-5-mini') || contains(name.value, 'text-embedding-3-large')].{quota:name.value, used:currentValue, limit:limit}" -o table

# A Data Zone Standard deployment (processing stays in the EU or US data zone).
# capacity is in units of 1,000 TPM for most models: 50 -> 50K TPM.
az cognitiveservices account deployment create -g "$RG" -n "$FOUNDRY_RESOURCE" \
  --deployment-name chat-dz --model-format OpenAI --model-name gpt-5-mini \
  --model-version "$(az cognitiveservices account list-models -g "$RG" -n "$FOUNDRY_RESOURCE" \
      --query "[?name=='gpt-5-mini'] | [-1].version" -o tsv)" \
  --sku-name DataZoneStandard --sku-capacity 50

# Inspect what a deployment really is: model, version, SKU, capacity, rate limits
az cognitiveservices account deployment show -g "$RG" -n "$FOUNDRY_RESOURCE" --deployment-name chat-dz \
  --query "{model:properties.model.name, version:properties.model.version, sku:sku.name, capacity:sku.capacity, limits:properties.rateLimits}"
