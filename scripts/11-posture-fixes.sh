#!/usr/bin/env bash
# ATLAS x Cloud - Steps 8.1 / 8.2: act on what Defender for Cloud reported (secure score 78 % on 24 Dec 2026).
#   contact     security contact: high severity alerts go to CONTACT_EMAIL and to Owners and Contributors
#   exemptions  accept in writing, until 28 Feb 2027, that the registry has no private network (needs ACR Premium)
#   roles       remove 5 Defender roles used by features that are off or services we do not have
#   member      second team member: Owner -> Contributor (guest accounts should not be Owner)
#   status      read only
# Safe to run again. Usage (Cloud Shell, Bash):  CONTACT_EMAIL=... bash scripts/11-posture-fixes.sh contact
set -eo pipefail
SUB=$(az account show --query id -o tsv)
CONTACT="https://management.azure.com/subscriptions/$SUB/providers/Microsoft.Security/securityContacts/default?api-version=2020-01-01-preview"
UNUSED="Defender Agentless VM Scan|Defender Kubernetes API Access|Defender Serverless Scanner|Defender Sensitive Data Discovery|Defender CSPM Storage Scanner Operator"

contact() {
  az rest --method put --url "$CONTACT" -o none --body "{\"properties\":{\"emails\":\"${CONTACT_EMAIL:?Set CONTACT_EMAIL}\",\"notificationsByRole\":{\"state\":\"On\",\"roles\":[\"Owner\",\"Contributor\"]},\"alertNotifications\":{\"state\":\"On\",\"minimalSeverity\":\"High\"}}}"
}

exemptions() {
  local acr mcsb="/subscriptions/$SUB/providers/Microsoft.Authorization/policyAssignments/SecurityCenterBuiltIn"
  acr=$(az acr show -n acratlaslt01 --query id -o tsv)
  for x in "atlas-acr-private-link containerRegistriesShouldUsePrivateLinkMonitoringEffect" \
           "atlas-acr-network-access containerRegistriesShouldNotAllowUnrestrictedNetworkAccessMonitoringEffect"; do
    set -- $x
    az policy exemption create -n "$1" --scope "$acr" --policy-assignment "$mcsb" \
      --policy-definition-reference-ids "$2" --exemption-category Waiver --expires-on 2027-02-28T23:00:00Z \
      --display-name "ATLAS - $1 (risk accepted)" \
      --description "Private link and IP rules need ACR Premium. Accepted for a student demo: Entra ID only, admin user and anonymous pull disabled, AcrPush for the CI identity only, every login and pull logged, no data or weights in the image." -o none
  done
}

roles() {
  az role assignment list --all --query "[?starts_with(roleDefinitionName,'Defender ')].[id,roleDefinitionName]" -o tsv |
    while IFS=$'\t' read -r id name; do
      if echo "$name" | grep -qxE "$UNUSED"; then az role assignment delete --ids "$id" -o none </dev/null; echo "Removed: $name"
      else echo "Kept:    $name"; fi
    done
}

member() {  # Contributor first, Owner removed only if Contributor is really there
  local me id
  me=$(az ad signed-in-user show --query id -o tsv)
  for id in $(az role assignment list --scope "/subscriptions/$SUB" --role Owner --query "[?principalType=='User' && principalId!='$me'].principalId" -o tsv); do
    az role assignment create --assignee-object-id "$id" --assignee-principal-type User --role Contributor --scope "/subscriptions/$SUB" -o none
    [ "$(az role assignment list --scope "/subscriptions/$SUB" --role Contributor --query "[?principalId=='$id'] | length(@)" -o tsv)" -ge 1 ]
    az role assignment delete --ids $(az role assignment list --scope "/subscriptions/$SUB" --role Owner --query "[?principalId=='$id'].id" -o tsv) -o none
    echo "Owner -> Contributor: $(az ad user show --id "$id" --query displayName -o tsv)"
  done
}

status() {
  echo "== Security contact"
  az rest --url "$CONTACT" --query "properties.{alerts:alertNotifications.state, from:alertNotifications.minimalSeverity, roles:join(', ',notificationsByRole.roles)}" -o table 2>/dev/null || echo "none"
  echo "== Exemptions"
  az rest --url "https://management.azure.com$(az acr show -n acratlaslt01 --query id -o tsv)/providers/Microsoft.Authorization/policyExemptions?api-version=2022-07-01-preview" --query "value[].{name:name, category:properties.exemptionCategory, expires:properties.expiresOn}" -o table
  echo "== Roles on the subscription"
  az role assignment list --scope "/subscriptions/$SUB" --query "[].{role:roleDefinitionName, type:principalType, who:principalName}" -o table | sed -E 's/[^ ]+(@|#EXT#)[^ ]*/(user)/'
}

case "${1:-}" in
  contact|exemptions|roles|member) "$1"; status ;;
  status) status ;;
  *) echo "Usage: $0 contact | exemptions | roles | member | status"; exit 1 ;;
esac
