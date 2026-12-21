#!/usr/bin/env bash
# ATLAS x Cloud - Step 1: governance (resource groups, tags, policies, alerts, budget, locks).
# Safe to run again: every command creates or updates, nothing is deleted.
# Usage (Cloud Shell, Bash):  ALERT_EMAIL=you@example.com bash scripts/01-governance.sh
set -eo pipefail

LOC=francecentral
SUB=$(az account show --query id -o tsv)
ALERT_EMAIL=${ALERT_EMAIL:?Set ALERT_EMAIL first}
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"
RG_DATA=rg-atlas-data; RG_APP=rg-atlas-app; RG_MON=rg-atlas-monitor

echo "== Resource providers"
for p in Microsoft.CloudShell Microsoft.Insights Microsoft.PolicyInsights Microsoft.Storage Microsoft.App Microsoft.OperationalInsights Microsoft.Network; do
  az provider register -n "$p" -o none
done

echo "== 1.1 + 1.2 Resource groups with tags"
for rg in $RG_DATA $RG_APP $RG_MON; do
  az group create -n "$rg" -l $LOC --tags $TAGS -o none
done

echo "== 1.3 Policy: allowed locations = France Central (whole subscription)"
az policy assignment create -n atlas-allowed-locations \
  --display-name "ATLAS - Allowed locations: France Central" \
  --policy e56962a6-4747-49cd-b67b-bf8b01975c4c \
  --params '{"listOfAllowedLocations":{"value":["francecentral"]}}' \
  --scope "/subscriptions/$SUB" -o none

echo "== 1.3 Policy: deny resources without the 4 tags (data and monitor groups)"
cat > /tmp/atlas-require-tags.json <<'JSON'
{ "if": { "anyOf": [
    { "field": "tags['project']", "exists": "false" },
    { "field": "tags['owner']", "exists": "false" },
    { "field": "tags['env']", "exists": "false" },
    { "field": "tags['data-classification']", "exists": "false" } ] },
  "then": { "effect": "deny" } }
JSON
az policy definition create -n atlas-require-tags --mode Indexed \
  --display-name "ATLAS - Deny resources without project tags" \
  --rules /tmp/atlas-require-tags.json -o none
for rg in $RG_DATA $RG_MON; do
  az policy assignment create -n atlas-deny-untagged -g "$rg" \
    --display-name "ATLAS - Deny untagged resources" \
    --policy atlas-require-tags -o none
done

echo "== 1.3 Policy: copy the group's tags onto new resources (app group)"
# Azure creates some resources itself in the app group (network cards, environment parts):
# a deny rule would block them, so here the tags are added automatically instead (Modify effect).
cat > /tmp/atlas-inherit-tags.json <<'JSON'
{ "if": { "anyOf": [
    { "field": "tags['project']", "exists": "false" },
    { "field": "tags['owner']", "exists": "false" },
    { "field": "tags['env']", "exists": "false" },
    { "field": "tags['data-classification']", "exists": "false" } ] },
  "then": { "effect": "modify", "details": {
    "roleDefinitionIds": [ "/providers/Microsoft.Authorization/roleDefinitions/4a9ae827-6dc8-4573-8ac7-8239d42aa03f" ],
    "operations": [
      { "operation": "addOrReplace", "field": "tags['project']", "value": "[resourceGroup().tags['project']]" },
      { "operation": "addOrReplace", "field": "tags['owner']", "value": "[resourceGroup().tags['owner']]" },
      { "operation": "addOrReplace", "field": "tags['env']", "value": "[resourceGroup().tags['env']]" },
      { "operation": "addOrReplace", "field": "tags['data-classification']", "value": "[resourceGroup().tags['data-classification']]" } ] } } }
JSON
az policy definition create -n atlas-inherit-tags --mode Indexed \
  --display-name "ATLAS - Inherit project tags from the resource group" \
  --rules /tmp/atlas-inherit-tags.json -o none
az policy assignment create -n atlas-inherit-tags -g $RG_APP \
  --display-name "ATLAS - Inherit tags from resource group" \
  --policy atlas-inherit-tags --mi-system-assigned --location $LOC \
  --role "Tag Contributor" --identity-scope "/subscriptions/$SUB/resourceGroups/$RG_APP" -o none

echo "== 1.6 Action group and deletion alerts (subscription-wide)"
AG_ID=$(az monitor action-group create -g $RG_MON -n ag-atlas-admins --short-name atlasadmin \
  --action email admin1 "$ALERT_EMAIL" --tags $TAGS --query id -o tsv)
az monitor activity-log alert create -g $RG_MON -n alert-atlas-rg-deleted \
  --scope "/subscriptions/$SUB" \
  --condition category=Administrative and operationName=Microsoft.Resources/subscriptions/resourceGroups/delete and status=Succeeded \
  --action-group "$AG_ID" --tags $TAGS \
  --description "A resource group was deleted" -o none
az monitor activity-log alert create -g $RG_MON -n alert-atlas-lock-removed \
  --scope "/subscriptions/$SUB" \
  --condition category=Administrative and operationName=Microsoft.Authorization/locks/delete and status=Succeeded \
  --action-group "$AG_ID" --tags $TAGS \
  --description "A resource lock was removed" -o none

echo "== 1.5 Budget (150 during the free trial, alerts at 50/80/100 %)"
cat > /tmp/atlas-budget.json <<JSON
{ "properties": { "category": "Cost", "amount": 150, "timeGrain": "Monthly",
  "timePeriod": { "startDate": "2026-12-01T00:00:00Z", "endDate": "2027-12-31T00:00:00Z" },
  "notifications": {
    "actual50":  { "enabled": true, "operator": "GreaterThanOrEqualTo", "threshold": 50,  "thresholdType": "Actual", "contactEmails": ["$ALERT_EMAIL"] },
    "actual80":  { "enabled": true, "operator": "GreaterThanOrEqualTo", "threshold": 80,  "thresholdType": "Actual", "contactEmails": ["$ALERT_EMAIL"] },
    "actual100": { "enabled": true, "operator": "GreaterThanOrEqualTo", "threshold": 100, "thresholdType": "Actual", "contactEmails": ["$ALERT_EMAIL"] } } } }
JSON
az rest --method put \
  --url "https://management.azure.com/subscriptions/$SUB/providers/Microsoft.Consumption/budgets/budget-atlas?api-version=2023-05-01" \
  --body @/tmp/atlas-budget.json -o none

echo "== 1.4 Locks (CanNotDelete) on the data and monitor groups"
for rg in $RG_DATA $RG_MON; do
  az lock create -n lock-no-delete --lock-type CanNotDelete -g "$rg" \
    --notes "ATLAS: tell the team before removing this lock" -o none
done

echo "== Done. Check:"
az group list --query "[?starts_with(name,'rg-atlas')].{name:name, location:location}" -o table
az policy assignment list --disable-scope-strict-match --query "[?starts_with(name,'atlas')].{name:name, scope:scope}" -o table
az lock list --query "[].{name:name, group:resourceGroup, level:level}" -o table
