#!/usr/bin/env bash
# Delete every resource group whose expiresOn tag (yyyy-mm-dd) is in the past.
# Run it daily from a scheduled GitHub Actions workflow or by hand.
#   ./teardown_expired.sh            dry run (default)
#   ./teardown_expired.sh --delete   really delete
set -euo pipefail
TODAY=$(date -u +%Y-%m-%d)
MODE=${1:-}

az group list --query "[?tags.expiresOn != null].{name:name, exp:tags.expiresOn}" -o tsv |
while read -r NAME EXP; do
  if [[ "$EXP" < "$TODAY" ]]; then
    if [[ "$MODE" == "--delete" ]]; then
      echo "deleting $NAME (expired $EXP)"
      az group delete --name "$NAME" --yes --no-wait
    else
      echo "[dry run] would delete $NAME (expired $EXP)"
    fi
  fi
done

# Soft-deleted Key Vaults and Foundry (Cognitive Services) accounts keep their
# names reserved. List them so a re-run of a lab does not fail on a name clash.
echo "soft-deleted key vaults:";        az keyvault list-deleted --query "[].name" -o tsv
echo "soft-deleted foundry accounts:";  az cognitiveservices account list-deleted --query "[].name" -o tsv
