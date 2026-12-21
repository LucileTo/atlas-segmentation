#!/usr/bin/env bash
# ATLAS x Cloud - Step 2: storage for the model weights.
# Safe to run again. Usage (Cloud Shell, Bash):  bash scripts/02-storage.sh
set -eo pipefail

LOC=francecentral
RG=rg-atlas-data
SA=${SA:-statlasmodelslt01}
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"

echo "== 2.1 Storage account $SA (LRS, TLS 1.2, no anonymous access, no shared keys)"
az storage account create -n $SA -g $RG -l $LOC \
  --sku Standard_LRS --kind StorageV2 \
  --min-tls-version TLS1_2 --https-only true \
  --allow-blob-public-access false --allow-shared-key-access false \
  --tags $TAGS -o none

echo "== 2.1 Versioning and soft delete (7 days)"
az storage account blob-service-properties update -n $SA -g $RG \
  --enable-versioning true \
  --enable-delete-retention true --delete-retention-days 7 \
  --enable-container-delete-retention true --container-delete-retention-days 7 -o none

echo "== 2.2 Private container 'models' (created through Azure Resource Manager, no key needed)"
az storage container-rm create --storage-account $SA -g $RG -n models --public-access off -o none

echo "== Data role for the person running this script (to copy the weights in)"
ME=$(az ad signed-in-user show --query id -o tsv)
SCOPE=$(az storage account show -n $SA -g $RG --query id -o tsv)/blobServices/default/containers/models
az role assignment create --assignee-object-id "$ME" --assignee-principal-type User \
  --role "Storage Blob Data Contributor" --scope "$SCOPE" -o none

echo "== Done. Check:"
az storage account show -n $SA -g $RG --query "{name:name, sku:sku.name, tls:minimumTlsVersion, publicBlob:allowBlobPublicAccess, sharedKey:allowSharedKeyAccess, location:location}" -o table
az storage account blob-service-properties show -n $SA -g $RG --query "{versioning:isVersioningEnabled, softDeleteDays:deleteRetentionPolicy.days}" -o table
az storage container-rm list --storage-account $SA -g $RG --query "[].{name:name, publicAccess:publicAccess}" -o table
