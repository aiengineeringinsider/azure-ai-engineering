#!/usr/bin/env bash
# One-time per environment: identities that GitHub Actions uses through OpenID Connect.
# No client secret exists anywhere. Two identities per environment:
#   id-plan-<env>   Reader on the subscription, state blob reader  -> pull requests
#   id-deploy-<env> Contributor + RBAC admin (constrained) on the workload resource group,
#                   state blob contributor                          -> protected environment only
set -euo pipefail
: "${REPO:?owner/repo}" "${ENV:?dev|prod}" "${SUB:?subscription id}" "${STATE_SA:?}" "${STATE_RG:=rg-tfstate}"
RG_ID="/subscriptions/$SUB/resourceGroups/rg-ragchat-$ENV"
STATE_ID=$(az storage account show -g "$STATE_RG" -n "$STATE_SA" --query id -o tsv)
az group create -n "rg-identities-$ENV" -l swedencentral -o none

make_identity() {   # name subject
  az identity create -g "rg-identities-$ENV" -n "$1" -o none
  az identity federated-credential create -g "rg-identities-$ENV" --identity-name "$1" -n github \
    --issuer https://token.actions.githubusercontent.com --subject "$2" \
    --audiences api://AzureADTokenExchange -o none
  az identity show -g "rg-identities-$ENV" -n "$1" --query principalId -o tsv
}

# Plan runs on pull requests: subject is the pull_request event, read-only rights.
PLAN=$(make_identity "id-plan-$ENV" "repo:$REPO:pull_request")
az role assignment create --assignee-object-id "$PLAN" --assignee-principal-type ServicePrincipal \
  --role Reader --scope "/subscriptions/$SUB" -o none
az role assignment create --assignee-object-id "$PLAN" --assignee-principal-type ServicePrincipal \
  --role "Storage Blob Data Reader" --scope "$STATE_ID" -o none

# Apply runs only in the GitHub environment, which has required reviewers.
DEPLOY=$(make_identity "id-deploy-$ENV" "repo:$REPO:environment:$ENV")
az group create -n "rg-ragchat-$ENV" -l swedencentral -o none
az role assignment create --assignee-object-id "$DEPLOY" --assignee-principal-type ServicePrincipal \
  --role Contributor --scope "$RG_ID" -o none
# Role assignments limited by a condition to the data-plane roles the stack grants.
az role assignment create --assignee-object-id "$DEPLOY" --assignee-principal-type ServicePrincipal \
  --role "Role Based Access Control Administrator" --scope "$RG_ID" \
  --condition "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {5e0bd9bd-7b93-4f28-af87-19fc36ad61bd, 3913510d-42f4-4e42-8a64-420c390055eb, 7f951dda-4ed3-4680-a7ca-43fe172d538d}))" \
  --condition-version 2.0 -o none
az role assignment create --assignee-object-id "$DEPLOY" --assignee-principal-type ServicePrincipal \
  --role "Storage Blob Data Contributor" --scope "$STATE_ID" -o none
echo "Set GitHub environment '$ENV' variables AZURE_CLIENT_ID (deploy) and AZURE_PLAN_CLIENT_ID (plan)."
