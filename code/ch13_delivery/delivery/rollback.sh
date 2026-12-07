#!/usr/bin/env bash
# Section 13.5: one-command rollback to the revision labelled 'previous'.
# Seconds, not minutes: the old revision is still provisioned, so no image pull or cold start.
# Labels live in the ingress traffic configuration, next to the weights.
set -euo pipefail
: "${RG:?}" "${APP:?}"
PREV=$(az containerapp ingress traffic show -g "$RG" -n "$APP" --query "[?label=='previous'].revisionName | [0]" -o tsv)
[[ -n "$PREV" ]] || { echo "no revision labelled 'previous'"; exit 1; }
CUR=$(az containerapp ingress traffic show -g "$RG" -n "$APP" --query "[?weight==\`100\`].revisionName | [0]" -o tsv)
az containerapp revision activate -g "$RG" -n "$APP" --revision "$PREV" -o none
az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$PREV=100" "$CUR=0" -o none
echo "rolled back $CUR -> $PREV; open an incident and keep $CUR for analysis"
