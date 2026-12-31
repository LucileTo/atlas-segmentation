#!/usr/bin/env bash
# ATLAS x Cloud - Step 5.3: deploy the inference app on Azure Container Apps.
# - Image pulled from the private registry by its digest (immutable: exactly the image Trivy scanned),
#   with the app's managed identity id-atlas-api (AcrPull). No registry password.
# - At start-up the container downloads model v1 with the same identity (Storage Blob Data Reader)
#   and refuses to start if its SHA-256 differs from the value committed in models/v1.sha256.
# - Secure by default: REQUIRED_ROLE=Radiologist, so every visitor is refused until Entra sign-in is
#   configured (step 5.4) and only users holding the Radiologist app role get in.
# - 4 vCPU / 8 GiB (3D nnU-Net on CPU), scale to zero when idle (pay only while it runs), HTTPS only.
# Safe to run again (creates, then updates). Usage (Cloud Shell, Bash):  bash scripts/06-deploy-app.sh
set -eo pipefail

RG_APP=rg-atlas-app; APP=atlas-app; ENV=cae-atlas
ACR=acratlaslt01
IMAGE=${IMAGE:-acratlaslt01.azurecr.io/atlas-app@sha256:a4c536610ac2868c6a2a4830a06eaef8bac4235a02456527a2ef9dc6cc89631a}
SA=statlasmodelslt01
MODEL_BLOB=${MODEL_BLOB:-"v1/ATLAS_nnUNet_Fold1_Epoch60(1).zip"}
MODEL_SHA256=${MODEL_SHA256:-b89e8aba37917549e3c26edc887214e293060f56f1e6546c4c33a417fda1d0a7}
# Signature of that SHA-256, made with Azure Key Vault (12-key-vault.sh). Not a secret.
MODEL_SIGNATURE=${MODEL_SIGNATURE:-$(cat "$(dirname "$0")/../models/v1.sig" 2>/dev/null || true)}
[ -n "$MODEL_SIGNATURE" ] || { echo "No signature: run 12-key-vault.sh sign first"; exit 1; }
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"
az config set extension.use_dynamic_install=yes_without_prompt -o none 2>/dev/null || true

ID_RES=$(az identity show -g $RG_APP -n id-atlas-api --query id -o tsv)
ID_CLIENT=$(az identity show -g $RG_APP -n id-atlas-api --query clientId -o tsv)
ENV_VARS=(STORAGE_ACCOUNT=$SA "MODEL_BLOB=$MODEL_BLOB" MODEL_SHA256=$MODEL_SHA256 "MODEL_SIGNATURE=$MODEL_SIGNATURE" AZURE_CLIENT_ID=$ID_CLIENT
          MODEL_VERSION=v1 MODEL_FOLDS=1 CHECKPOINT_NAME=checkpoint_latest.pth USE_MIRRORING=false
          REQUIRED_ROLE=Radiologist)

if ! az containerapp show -g $RG_APP -n $APP -o none 2>/dev/null; then
  echo "== Creating $APP"
  az containerapp create -g $RG_APP -n $APP --environment $ENV \
    --image "$IMAGE" --registry-server $ACR.azurecr.io --registry-identity "$ID_RES" \
    --user-assigned "$ID_RES" --workload-profile-name Consumption \
    --cpu 4 --memory 8Gi --min-replicas 0 --max-replicas 1 \
    --ingress external --target-port 8501 --transport auto \
    --env-vars "${ENV_VARS[@]}" --tags $TAGS -o none
else
  echo "== Updating $APP"
  az containerapp update -g $RG_APP -n $APP --image "$IMAGE" \
    --cpu 4 --memory 8Gi --min-replicas 0 --max-replicas 1 \
    --set-env-vars "${ENV_VARS[@]}" -o none
fi
az containerapp ingress update -g $RG_APP -n $APP --allow-insecure false -o none

echo "== Checks"
az containerapp show -g $RG_APP -n $APP --query "{state:properties.runningStatus, provisioning:properties.provisioningState, url:properties.configuration.ingress.fqdn, image:properties.template.containers[0].image, cpu:properties.template.containers[0].resources.cpu, memory:properties.template.containers[0].resources.memory, minReplicas:properties.template.scale.minReplicas, httpsOnly:!properties.configuration.ingress.allowInsecure}" -o yaml
echo "Open https://$(az containerapp show -g $RG_APP -n $APP --query properties.configuration.ingress.fqdn -o tsv) to wake the app, then:"
echo "  az containerapp logs show -g $RG_APP -n $APP --type console --tail 30"
