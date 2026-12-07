#!/usr/bin/env bash
# Chapter 6: an AKS cluster for the RAG API with workload identity, ACR pull, autoscaling,
# and an optional GPU node pool. Run from code/. Costs money while it exists: see teardown.
set -euo pipefail
source ch04_foundations/.env.lab
: "${ACR:?}"
AKS=aks-aibook; NS=rag; SA=rag-api; UAMI=id-rag-api-aks

# 1. Cluster: OIDC issuer + workload identity; system pool on 3 zones; ACR attached
az aks create -g "$RG" -n "$AKS" --location "$LOCATION" \
  --tier standard --kubernetes-version "$(az aks get-versions -l "$LOCATION" \
      --query "values[?isDefault].version | [0]" -o tsv)" \
  --nodepool-name system --node-count 3 --node-vm-size Standard_D4ds_v5 --zones 1 2 3 \
  --network-plugin azure --network-plugin-mode overlay \
  --enable-oidc-issuer --enable-workload-identity \
  --enable-cluster-autoscaler --min-count 3 --max-count 6 \
  --attach-acr "$ACR" --enable-managed-identity --generate-ssh-keys -o none

# 2. User pool for application pods (keeps the system pool for CoreDNS, metrics, etc.)
az aks nodepool add -g "$RG" --cluster-name "$AKS" -n apps --mode User \
  --node-vm-size Standard_D8ds_v5 --zones 1 2 3 \
  --enable-cluster-autoscaler --min-count 2 --max-count 10 -o none

# 3. Optional GPU pool for self-hosted models: tainted so only GPU workloads land there,
#    scales to zero when idle. Check regional quota for the NC family first.
if [[ "${WITH_GPU:-0}" == "1" ]]; then
  az aks nodepool add -g "$RG" --cluster-name "$AKS" -n gpu --mode User \
    --node-vm-size Standard_NC24ads_A100_v4 --gpu-driver Install \
    --node-taints sku=gpu:NoSchedule --labels accelerator=nvidia \
    --enable-cluster-autoscaler --min-count 0 --max-count 2 -o none
fi

# 4. Workload identity: UAMI + federated credential bound to namespace/service account
az identity create -g "$RG" -n "$UAMI" -o none
CLIENT_ID=$(az identity show -g "$RG" -n "$UAMI" --query clientId -o tsv)
PRINCIPAL_ID=$(az identity show -g "$RG" -n "$UAMI" --query principalId -o tsv)
ISSUER=$(az aks show -g "$RG" -n "$AKS" --query oidcIssuerProfile.issuerUrl -o tsv)
az identity federated-credential create -g "$RG" --identity-name "$UAMI" -n "fc-$NS-$SA" \
  --issuer "$ISSUER" --subject "system:serviceaccount:$NS:$SA" \
  --audiences api://AzureADTokenExchange -o none

FOUNDRY_ID=$(az cognitiveservices account show -g "$RG" -n "$FOUNDRY_RESOURCE" --query id -o tsv)
az role assignment create --assignee-object-id "$PRINCIPAL_ID" --assignee-principal-type ServicePrincipal \
  --role "Cognitive Services OpenAI User" --scope "$FOUNDRY_ID" -o none
SEARCH_ID=$(az search service show -g "$RG" -n "${SEARCH_NAME:?}" --query id -o tsv)
az role assignment create --assignee-object-id "$PRINCIPAL_ID" --assignee-principal-type ServicePrincipal \
  --role "Search Index Data Reader" --scope "$SEARCH_ID" -o none

# 5. Deploy the chart
az aks get-credentials -g "$RG" -n "$AKS" --overwrite-existing
helm upgrade --install rag-api ch06_containers/aks/rag-api -n "$NS" --create-namespace \
  --set image.repository="$ACR.azurecr.io/rag-api" --set image.tag="${VERSION:-1.0.0}" \
  --set workloadIdentity.clientId="$CLIENT_ID" \
  --set env.FOUNDRY_RESOURCE="$FOUNDRY_RESOURCE" --set env.SEARCH_ENDPOINT="https://$SEARCH_NAME.search.windows.net" \
  --wait --timeout 10m
kubectl -n "$NS" rollout status deploy/rag-api
kubectl -n "$NS" get hpa,pdb,pods -o wide

# Rollback the release:   helm rollback rag-api -n "$NS"
# Teardown the cluster:   az aks delete -g "$RG" -n "$AKS" --yes --no-wait
