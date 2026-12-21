#!/usr/bin/env bash
# ATLAS x Cloud - Step 5.4: Entra ID sign-in in front of the app, restricted to the Radiologist app role.
# - App registration "atlas-app" (single tenant) with one app role, Radiologist.
# - Its service principal requires an assignment: only users given the role can even get a token.
# - Container Apps built-in authentication (Easy Auth): every request must be signed in, otherwise
#   redirect to the Entra sign-in page. No client secret: Easy Auth only asks Entra for an ID token.
# - The app itself checks the Radiologist role again (REQUIRED_ROLE, defence in depth).
# Members given the role: the signed-in user (Lucile) and the guest Mahsa (MEMBER_EMAIL).
# Safe to run again. Usage (Cloud Shell, Bash):  bash scripts/07-auth.sh
set -eo pipefail

RG_APP=rg-atlas-app; APP=atlas-app; REG=atlas-app
MEMBER_EMAIL=${MEMBER_EMAIL:-Mahsa_Amini-Valashani@etu.ube.fr}
az config set extension.use_dynamic_install=yes_without_prompt -o none 2>/dev/null || true

FQDN=$(az containerapp show -g $RG_APP -n $APP --query properties.configuration.ingress.fqdn -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
REDIRECT="https://$FQDN/.auth/login/aad/callback"

echo "== App registration $REG with the Radiologist app role"
APP_ID=$(az ad app list --display-name $REG --query "[0].appId" -o tsv)
if [ -z "$APP_ID" ]; then
  ROLE_ID=$(cat /proc/sys/kernel/random/uuid)
  printf '[{"allowedMemberTypes":["User"],"description":"Can upload a liver MRI and get its segmentation","displayName":"Radiologist","isEnabled":true,"value":"Radiologist","id":"%s"}]' "$ROLE_ID" > /tmp/roles.json
  APP_ID=$(az ad app create --display-name $REG --sign-in-audience AzureADMyOrg \
    --web-redirect-uris "$REDIRECT" --enable-id-token-issuance true \
    --app-roles @/tmp/roles.json --query appId -o tsv)
fi
ROLE_ID=$(az ad app show --id $APP_ID --query "appRoles[?value=='Radiologist'].id | [0]" -o tsv)

echo "== Service principal: assignment required (no role, no token)"
az ad sp show --id $APP_ID -o none 2>/dev/null || az ad sp create --id $APP_ID -o none
SP_ID=$(az ad sp show --id $APP_ID --query id -o tsv)
az ad sp update --id $APP_ID --set appRoleAssignmentRequired=true

give_role() {  # user object id
  if az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP_ID/appRoleAssignedTo" \
       --query "value[?principalId=='$1'] | length(@)" -o tsv | grep -q '^[1-9]'; then
    echo "   (already assigned)"; return 0; fi
  az rest --method post --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP_ID/appRoleAssignedTo" \
    --body "{\"principalId\":\"$1\",\"resourceId\":\"$SP_ID\",\"appRoleId\":\"$ROLE_ID\"}" -o none
}
echo "== Radiologist role for Lucile and Mahsa"
give_role "$(az ad signed-in-user show --query id -o tsv)"
MAHSA=$(az ad user list --filter "mail eq '$MEMBER_EMAIL'" --query "[0].id" -o tsv)
[ -n "$MAHSA" ] && give_role "$MAHSA" || echo "   (guest $MEMBER_EMAIL not found)"

echo "== Container Apps authentication: sign-in required, Entra ID, no client secret"
az containerapp auth microsoft update -g $RG_APP -n $APP --client-id $APP_ID \
  --issuer "https://login.microsoftonline.com/$TENANT/v2.0" --yes -o none
az containerapp auth update -g $RG_APP -n $APP --enabled true \
  --unauthenticated-client-action RedirectToLoginPage --redirect-provider AzureActiveDirectory \
  --require-https true -o none

echo "== Checks"
az ad app show --id $APP_ID --query "{name:displayName, appId:appId, audience:signInAudience, idTokens:web.implicitGrantSettings.enableIdTokenIssuance, redirect:web.redirectUris[0], roles:appRoles[].value}" -o yaml
az ad sp show --id $APP_ID --query "{assignmentRequired:appRoleAssignmentRequired}" -o yaml
az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP_ID/appRoleAssignedTo" --query "value[].{user:principalDisplayName, type:principalType}" -o table
az containerapp auth show -g $RG_APP -n $APP --query "{enabled:platform.enabled, unauthenticated:globalValidation.unauthenticatedClientAction, provider:identityProviders.azureActiveDirectory.registration.clientId, secret:identityProviders.azureActiveDirectory.registration.clientSecretSettingName}" -o yaml
echo "Anonymous request (expect 302 to login.microsoftonline.com):"
curl -s -o /dev/null -w "%{http_code} -> %{redirect_url}\n" "https://$FQDN/" | cut -c1-90
