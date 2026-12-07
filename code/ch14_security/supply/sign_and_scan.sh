#!/usr/bin/env bash
# Section 14.3: sign the image that passed CI, scan it, and verify before release.
# Runs in the release workflow of Chapter 13 after the build job, with the deploy identity
# holding Key Vault Crypto User (sign) and Key Vault Certificates User (read the cert).
set -euo pipefail
: "${ACR:?}" "${REPO:?}" "${DIGEST:?}" "${AKV:?}" "${CERT:?}"
IMAGE="$ACR.azurecr.io/$REPO@$DIGEST"          # always by digest: a tag can be moved after signing

# 1. Vulnerability scan: fail on fixable critical and high findings in the OS and Python layers.
trivy image --exit-code 1 --ignore-unfixed --severity CRITICAL,HIGH --scanners vuln "$IMAGE"

# 2. Software bill of materials, attached to the image as an OCI referrer.
trivy image --format cyclonedx --output sbom.cdx.json "$IMAGE"
oras attach --artifact-type application/vnd.cyclonedx+json "$IMAGE" sbom.cdx.json

# 3. Sign with a certificate in Key Vault (Notary Project). The key never leaves Key Vault.
KEY_ID=$(az keyvault certificate show -n "$CERT" --vault-name "$AKV" --query kid -o tsv)
notation sign --signature-format cose --id "$KEY_ID" --plugin azure-kv \
  --plugin-config credential_type=workloadid "$IMAGE"

# 4. Verify with the trust policy that production uses (only this certificate, this registry).
notation verify "$IMAGE"
echo "signed and verified: $IMAGE"
