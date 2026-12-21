#!/usr/bin/env bash
# ATLAS x Cloud - Step 4 (registry): private Azure Container Registry, used without any secret.
# - GitHub Actions pushes images with OpenID Connect (OIDC) workload identity federation:
#   GitHub issues a short-lived token for this repository's main branch, Entra ID exchanges it,
#   and the identity id-atlas-github can only push to this registry (AcrPush). No password stored in GitHub.
# - The app pulls with its managed identity id-atlas-api (AcrPull). No admin user, no anonymous pull.
# - Registry login and push/pull events go to the Log Analytics workspace (audit trail).
# Registry and GitHub identity live in rg-atlas-data (locked, kept when rg-atlas-app is rebuilt for the demo).
# Safe to run again. Usage (Cloud Shell, Bash):  bash scripts/05-registry.sh
set -eo pipefail

LOC=francecentral
RG_DATA=rg-atlas-data; RG_APP=rg-atlas-app; RG_MON=rg-atlas-monitor
ACR=${ACR:-acratlaslt01}
REPO=${REPO:-LucileTo/atlas-segmentation}
# GitHub's OIDC subject now includes the immutable owner and repository IDs (a renamed or re-created
# repository with the same name cannot reuse this trust). IDs from: gh api repos/$REPO --jq '.owner.id, .id'
OIDC_SUBJECT=${OIDC_SUBJECT:-"repo:LucileTo@253714565/atlas-segmentation@1418767529:ref:refs/heads/main"}
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"

echo "== Provider"
az provider register -n Microsoft.ContainerRegistry --wait -o none

echo "== Registry $ACR (Basic SKU, admin user disabled, anonymous pull disabled)"
if ! az acr show -n $ACR -o none 2>/dev/null; then
  az acr create -g $RG_DATA -n $ACR -l $LOC --sku Basic --admin-enabled false --tags $TAGS -o none
fi
ACR_ID=$(az acr show -n $ACR --query id -o tsv)

echo "== Identity for GitHub Actions (federated with the main branch of $REPO, no secret)"
az identity create -g $RG_DATA -n id-atlas-github -l $LOC --tags $TAGS -o none
GH_CLIENT=$(az identity show -g $RG_DATA -n id-atlas-github --query clientId -o tsv)
GH_PRINCIPAL=$(az identity show -g $RG_DATA -n id-atlas-github --query principalId -o tsv)
az identity federated-credential create -g $RG_DATA --identity-name id-atlas-github -n github-main \
  --issuer https://token.actions.githubusercontent.com \
  --subject "$OIDC_SUBJECT" \
  --audiences api://AzureADTokenExchange -o none

assign() {  # role, principal, scope (retries while a new identity propagates in Entra ID)
  for i in $(seq 1 10); do
    az role assignment create --assignee-object-id "$2" --assignee-principal-type ServicePrincipal \
      --role "$1" --scope "$3" -o none 2>/dev/null && return 0
    sleep 10
  done
  echo "Could not assign $1"; return 1
}
echo "== Roles: GitHub may only push to this registry; the app may only pull from it"
assign AcrPush "$GH_PRINCIPAL" "$ACR_ID"
API_PRINCIPAL=$(az identity show -g $RG_APP -n id-atlas-api --query principalId -o tsv)
assign AcrPull "$API_PRINCIPAL" "$ACR_ID"

echo "== Audit: registry logins and repository events to log-atlas"
WS_ID=$(az monitor log-analytics workspace show -g $RG_MON -n log-atlas --query id -o tsv)
az monitor diagnostic-settings create -n diag-acr-atlas --resource "$ACR_ID" --workspace "$WS_ID" \
  --logs '[{"category":"ContainerRegistryLoginEvents","enabled":true},{"category":"ContainerRegistryRepositoryEvents","enabled":true}]' \
  -o none 2>/dev/null || echo "(diag-acr-atlas already exists)"

echo "== Checks"
az acr show -n $ACR --query "{name:name, sku:sku.name, location:location, adminUser:adminUserEnabled, anonymousPull:anonymousPullEnabled, loginServer:loginServer}" -o table
az role assignment list --scope "$ACR_ID" --query "[].{role:roleDefinitionName, principal:principalId}" -o table
az identity federated-credential list -g $RG_DATA --identity-name id-atlas-github --query "[].{name:name, subject:subject}" -o table
echo "GitHub workflow values (identifiers, not secrets):"
echo "  AZURE_CLIENT_ID=$GH_CLIENT"
echo "  AZURE_TENANT_ID=$(az account show --query tenantId -o tsv)"
echo "  AZURE_SUBSCRIPTION_ID=$(az account show --query id -o tsv)"
