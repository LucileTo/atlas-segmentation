#!/usr/bin/env bash
# ATLAS x Cloud - Steps 5.1, 5.2 and 6.1: hosting platform that does not depend on the model.
# Log Analytics workspace, virtual network, Container Apps environment (inside the VNet),
# user-assigned identity for the app (read-only on the weights), storage access logs.
# No secret is used anywhere: logs go through Azure Monitor diagnostic settings, not workspace keys.
# Safe to run again. Usage (Cloud Shell, Bash):  bash scripts/04-platform.sh
set -eo pipefail

LOC=francecentral
RG_APP=rg-atlas-app; RG_MON=rg-atlas-monitor; RG_DATA=rg-atlas-data
SA=${SA:-statlasmodelslt01}
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"
az config set extension.use_dynamic_install=yes_without_prompt extension.dynamic_install_allow_preview=true -o none 2>/dev/null || true

echo "== Quota check (Container Apps cores in $LOC)"
az containerapp env list-usages --location $LOC -o table 2>/dev/null || echo "(quota listing not available, continuing)"

echo "== 6.1 Log Analytics workspace (30-day retention: logs hold IP addresses and user names)"
az monitor log-analytics workspace create -g $RG_MON -n log-atlas -l $LOC \
  --retention-time 30 --tags $TAGS -o none
WS_ID=$(az monitor log-analytics workspace show -g $RG_MON -n log-atlas --query id -o tsv)

echo "== 5.1 Virtual network: one subnet for the app environment, one for private endpoints (step 7)"
az network vnet create -g $RG_APP -n vnet-atlas -l $LOC --address-prefixes 10.10.0.0/16 --tags $TAGS -o none
az network vnet subnet create -g $RG_APP --vnet-name vnet-atlas -n snet-aca \
  --address-prefixes 10.10.0.0/23 --delegations Microsoft.App/environments -o none 2>/dev/null \
  || echo "(snet-aca already exists)"
az network vnet subnet create -g $RG_APP --vnet-name vnet-atlas -n snet-pe \
  --address-prefixes 10.10.2.0/24 -o none 2>/dev/null || echo "(snet-pe already exists)"
SUBNET_ID=$(az network vnet subnet show -g $RG_APP --vnet-name vnet-atlas -n snet-aca --query id -o tsv)

echo "== 5.1 Container Apps environment inside the VNet (logs through Azure Monitor, no key)"
if ! az containerapp env show -g $RG_APP -n cae-atlas -o none 2>/dev/null; then
  az containerapp env create -g $RG_APP -n cae-atlas -l $LOC \
    --infrastructure-subnet-resource-id "$SUBNET_ID" --internal-only false \
    --enable-workload-profiles true --logs-destination azure-monitor \
    --tags $TAGS -o none
fi
ENV_ID=$(az containerapp env show -g $RG_APP -n cae-atlas --query id -o tsv)
az monitor diagnostic-settings create -n diag-cae-atlas --resource "$ENV_ID" --workspace "$WS_ID" \
  --logs '[{"categoryGroup":"allLogs","enabled":true}]' -o none

echo "== 5.2 Identity of the app: read-only on the 'models' container, nothing else"
az identity create -g $RG_APP -n id-atlas-api -l $LOC --tags $TAGS -o none
PRINCIPAL=$(az identity show -g $RG_APP -n id-atlas-api --query principalId -o tsv)
SA_ID=$(az storage account show -n $SA -g $RG_DATA --query id -o tsv)
for i in 1 2 3 4 5 6; do
  az role assignment create --assignee-object-id "$PRINCIPAL" --assignee-principal-type ServicePrincipal \
    --role "Storage Blob Data Reader" --scope "$SA_ID/blobServices/default/containers/models" -o none && break
  sleep 10
done

echo "== 6.1 Storage access logs: every read, write and delete of the weights"
az monitor diagnostic-settings create -n diag-blob-atlas --resource "$SA_ID/blobServices/default" --workspace "$WS_ID" \
  --logs '[{"category":"StorageRead","enabled":true},{"category":"StorageWrite","enabled":true},{"category":"StorageDelete","enabled":true}]' \
  --metrics '[{"category":"Transaction","enabled":true}]' -o none

echo "== Done. Check:"
az resource list -g $RG_APP --query "[].{name:name, type:type, location:location}" -o table
az resource list -g $RG_MON --query "[?type=='Microsoft.OperationalInsights/workspaces'].{name:name, location:location}" -o table
az containerapp env show -g $RG_APP -n cae-atlas --query "{state:properties.provisioningState, subnet:properties.vnetConfiguration.infrastructureSubnetId, staticIp:properties.staticIp}" -o table
az role assignment list --assignee "$PRINCIPAL" --all --query "[].{role:roleDefinitionName, scope:scope}" -o table
az monitor diagnostic-settings list --resource "$SA_ID/blobServices/default" --query "[].{name:name, workspace:workspaceId}" -o table
