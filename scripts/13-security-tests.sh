#!/usr/bin/env bash
# ATLAS x Cloud - Steps 0.5 and 6.3: two test accounts and the security tests.
#   accounts  radiologist.test (Radiologist app role, no Azure role) and
#             operator.test (Contributor on rg-atlas-app only, no app role).
#             The first password is random and never shown: set a new one in the portal
#             (Entra ID > Users > the account > Reset password).
#   owner     tests that need no test account: anonymous visitor, HTTP, the two policies
#   operator  run in a Cloud Shell signed in as operator.test: weights, data group, app group
# Expected refusals: a test passes only if the refusal is the expected one.
set -o pipefail
RG_APP=rg-atlas-app; RG_DATA=rg-atlas-data; SA=statlasmodelslt01; REG=atlas-app; LOC=francecentral
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"
G=https://graph.microsoft.com/v1.0
ok() { echo "PASS  $1"; }; ko() { echo "FAIL  $1"; }
refused() {  # label, expected text, command...
  local l=$1 e=$2 out; shift 2
  if out=$("$@" 2>&1); then ko "$l: accepted"; return 1; fi
  if grep -q "$e" <<<"$out"; then ok "$l: refused ($e)"; else ko "$l: other error: ${out:0:220}"; fi
}

case "${1:-}" in
accounts)
  set -e
  DOM=$(az rest --url "$G/domains" --query "value[?isDefault].id | [0]" -o tsv)
  SP=$(az ad sp list --display-name $REG --query "[0].id" -o tsv)
  ROLE=$(az ad sp show --id "$SP" --query "appRoles[?value=='Radiologist'].id | [0]" -o tsv)
  for U in radiologist.test operator.test; do
    if [ -z "$(az ad user list --upn "$U@$DOM" --query "[0].id" -o tsv)" ]; then
      az ad user create --display-name $U --user-principal-name "$U@$DOM" \
        --password "$(openssl rand -base64 30)aA1!" --force-change-password-next-sign-in true -o none
      echo "== Created $U@$DOM"
    fi
  done
  sleep 15
  R=$(az ad user show --id "radiologist.test@$DOM" --query id -o tsv)
  O=$(az ad user show --id "operator.test@$DOM" --query id -o tsv)
  N=$(az rest --url "$G/users/$R/appRoleAssignments" --query "length(value[?resourceId=='$SP'])" -o tsv)
  [ "$N" != 0 ] || az rest --method post --url "$G/servicePrincipals/$SP/appRoleAssignedTo" \
    --body "{\"principalId\":\"$R\",\"resourceId\":\"$SP\",\"appRoleId\":\"$ROLE\"}" -o none
  az role assignment create --assignee-object-id "$O" --assignee-principal-type User --role Contributor \
    --scope "$(az group show -n $RG_APP --query id -o tsv)" -o none
  for I in "$R" "$O"; do
    az ad user show --id "$I" --query userPrincipalName -o tsv
    echo "   app roles:   $(az rest --url "$G/users/$I/appRoleAssignments" --query "value[].resourceDisplayName" -o tsv | tr '\n' ' ')"
    echo "   Azure roles: $(az role assignment list --all --assignee "$I" --query "[].[roleDefinitionName,resourceGroup]" -o tsv | tr '\t\n' '  ')"
  done
  ;;
owner)
  date -u
  H=$(az containerapp show -g $RG_APP -n $REG --query properties.configuration.ingress.fqdn -o tsv 2>/dev/null)
  C=$(curl -s -m 60 -o /dev/null -w '%{http_code}' "https://$H/")
  [[ "$C" =~ ^(401|302)$ ]] && ok "Anonymous visitor: refused ($C)" || ko "Anonymous visitor: $C"
  C=$(curl -s -m 30 -o /dev/null -w '%{http_code} %{redirect_url}' "http://$H/")
  [[ "$C" == 301\ https://* ]] && ok "HTTP: redirected to HTTPS" || ko "HTTP: $C"
  refused "Resource without tags" "Deny untagged resources" az storage account create -n stpolicytestnotag02 -g $RG_DATA -l $LOC --sku Standard_LRS -o none
  refused "Resource in Germany" "Allowed locations: France Central" az storage account create -n stpolicytestgwc02 -g $RG_DATA -l germanywestcentral --sku Standard_LRS --tags $TAGS -o none
  echo "Test accounts left behind: $(az storage account list --query "length([?starts_with(name,'stpolicytest')])" -o tsv)"
  ;;
operator)
  date -u; az account show --query user.name -o tsv
  [ "$(az group show -n $RG_APP --query name -o tsv 2>/dev/null)" = $RG_APP ] && ok "Can see $RG_APP (own work)" || ko "Cannot see $RG_APP"
  refused "Read the data group" "AuthorizationFailed" az group show -n $RG_DATA -o none
  refused "Delete the data group" "AuthorizationFailed" az group delete -n $RG_DATA --yes
  if az storage blob list --account-name $SA -c models --auth-mode login -o none 2>/tmp/e; then ko "List the weights: accepted"
  else ok "List the weights: refused"; head -c 300 /tmp/e; echo; fi
  ;;
*) echo "Usage: $0 accounts | owner | operator"; exit 1;;
esac
