#!/usr/bin/env bash
# ATLAS x Cloud - Phase 0.3 / 1.5 / 1.6 / 2.3: give the second team member access.
# Invites her as a guest (B2B), makes her Contributor of the subscription (Owner until 24 Dec 2026, reduced after a
# Defender for Cloud recommendation: she can manage resources, not access rights, locks or policies), gives her the data role
# on the 'models' container, and adds her email to the deletion alerts and to the budget.
# Safe to run again. Usage (Cloud Shell, Bash):
#   MEMBER_EMAIL=... OWNER_EMAIL=... bash scripts/03-team-access.sh
set -eo pipefail

MEMBER_EMAIL=${MEMBER_EMAIL:?Set MEMBER_EMAIL}
OWNER_EMAIL=${OWNER_EMAIL:?Set OWNER_EMAIL}
SUB=$(az account show --query id -o tsv)
SA=${SA:-statlasmodelslt01}

echo "== 0.3 Guest invitation (Microsoft Graph)"
ID=$(az ad user list --filter "mail eq '$MEMBER_EMAIL'" --query "[0].id" -o tsv)
if [ -z "$ID" ]; then
  ID=$(az rest --method post --url https://graph.microsoft.com/v1.0/invitations \
    --body "{\"invitedUserEmailAddress\":\"$MEMBER_EMAIL\",\"inviteRedirectUrl\":\"https://portal.azure.com\",\"sendInvitationMessage\":true}" \
    --query invitedUser.id -o tsv)
  echo "Invitation sent."
else
  echo "Guest already exists."
fi

assign () {  # role, scope - retried because a new guest takes a moment to be visible everywhere
  for i in 1 2 3 4 5 6 7 8 9 10; do
    if az role assignment create --assignee-object-id "$ID" --assignee-principal-type User \
         --role "$1" --scope "$2" -o none 2>/dev/null; then echo "Role '$1' OK"; return 0; fi
    sleep 10
  done
  echo "Role '$1' FAILED"; return 1
}

echo "== 0.3 Contributor on the subscription"
assign "Contributor" "/subscriptions/$SUB"

echo "== 2.3 Storage Blob Data Contributor on the 'models' container"
assign "Storage Blob Data Contributor" "$(az storage account show -n $SA -g rg-atlas-data --query id -o tsv)/blobServices/default/containers/models"

echo "== 1.6 Add her email to the action group"
if az monitor action-group show -g rg-atlas-monitor -n ag-atlas-admins --query "emailReceivers[].emailAddress" -o tsv | grep -qix "$MEMBER_EMAIL"; then
  echo "Already in the action group."
else
  az monitor action-group update -g rg-atlas-monitor -n ag-atlas-admins \
    --add-action email admin2 "$MEMBER_EMAIL" -o none
fi

echo "== 1.5 Add her email to the budget alerts"
URL="https://management.azure.com/subscriptions/$SUB/providers/Microsoft.Consumption/budgets/budget-atlas?api-version=2023-05-01"
ETAG=$(az rest --url "$URL" --query eTag -o json)  # JSON string, quotes included
N() { echo "\"actual$1\": { \"enabled\": true, \"operator\": \"GreaterThanOrEqualTo\", \"threshold\": $1, \"thresholdType\": \"Actual\", \"contactEmails\": [\"$OWNER_EMAIL\", \"$MEMBER_EMAIL\"] }"; }
cat > /tmp/atlas-budget.json <<JSON
{ "eTag": $ETAG, "properties": { "category": "Cost", "amount": 150, "timeGrain": "Monthly",
  "timePeriod": { "startDate": "2026-12-01T00:00:00Z", "endDate": "2027-12-31T00:00:00Z" },
  "notifications": { $(N 50), $(N 80), $(N 100) } } }
JSON
az rest --method put --url "$URL" --body @/tmp/atlas-budget.json -o none

echo "== Done. Check:"
az role assignment list --assignee "$ID" --all --query "[].{role:roleDefinitionName, scope:scope}" -o table
az monitor action-group show -g rg-atlas-monitor -n ag-atlas-admins --query "emailReceivers[].{name:name, status:status}" -o table
az rest --url "$URL" --query "properties.notifications.actual50.contactEmails" -o tsv
