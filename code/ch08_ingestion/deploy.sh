#!/usr/bin/env bash
# Lab 8: deploy the ingestion pipeline and push a document through it. Run from code/.
set -euo pipefail
set -a; source ch04_foundations/.env.lab; set +a        # RG, FOUNDRY_RESOURCE, STORAGE_ACCOUNT_URL, ...
: "${SEARCH_NAME:?}"
DOCS=$(echo "$STORAGE_ACCOUNT_URL" | cut -d/ -f3 | cut -d. -f1)
export SEARCH_ENDPOINT="https://$SEARCH_NAME.search.windows.net"

# 1. The index (hybrid + vectorizer + semantic config + groups field)
python -m ch08_ingestion.index_schema

# 2. Infrastructure: Service Bus, Event Grid system topic + subscription, Function App, roles
az storage container create --account-name "$DOCS" -n docs --auth-mode login -o none
OUT=$(az deployment group create -g "$RG" -n ch08 -f ch08_ingestion/infra/main.bicep \
  -p docsStorageName="$DOCS" foundryName="$FOUNDRY_RESOURCE" searchName="$SEARCH_NAME" \
  --query properties.outputs -o json)
FN=$(echo "$OUT" | python -c "import sys,json;print(json.load(sys.stdin)['functionApp']['value'])")

# 3. Code: package shared modules with the function and publish (remote build installs requirements)
./ch08_ingestion/functions/build.sh
(cd ch08_ingestion/functions/dist && func azure functionapp publish "$FN" --python)

# 4. Push a document and watch it arrive in the index
az storage blob upload --account-name "$DOCS" -c docs -n handbook/leave-policy.pdf \
  -f ch08_ingestion/samples/leave-policy.pdf --auth-mode login --overwrite
sleep 60
python - <<'PY'
import os
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
c = SearchClient(os.environ["SEARCH_ENDPOINT"], "docs-v1", DefaultAzureCredential())
r = c.search("parental leave", select=["title", "section", "chunk_index"], top=3, include_total_count=True)
print("total chunks matching:", r.get_count())
for d in r: print(d["title"], "|", d["section"], "|", d["chunk_index"])
PY
