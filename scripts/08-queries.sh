#!/usr/bin/env bash
# ATLAS x Cloud - Step 6.2: saved KQL queries in the Log Analytics workspace (audit trail and monitoring).
# They answer the questions an auditor or the team would ask: who read the model weights, which inferences
# ran and how long they took (no file name, no image content is ever logged), what went wrong, and who
# pushed or pulled which container image. Each query is then run once to show its latest results.
# Safe to run again. Usage (Cloud Shell, Bash):  bash scripts/08-queries.sh
set -eo pipefail

RG_MON=rg-atlas-monitor; WS=log-atlas
az config set extension.use_dynamic_install=yes_without_prompt -o none 2>/dev/null || true
WS_GUID=$(az monitor log-analytics workspace show -g $RG_MON -n $WS --query customerId -o tsv)

save() {  # id, display name, query
  az monitor log-analytics workspace saved-search create -g $RG_MON --workspace-name $WS -n "$1" \
    --category "ATLAS" --display-name "$2" --saved-query "$3" -o none
  echo "== $2"
  az monitor log-analytics query -w "$WS_GUID" --analytics-query "$3 | take 8" -t P1D -o table 2>/dev/null \
    || echo "   (no rows yet, or the table is not created yet)"
}

save atlas-weights-access "ATLAS - Who accessed the model weights" \
'StorageBlobLogs
| where AccountName == "statlasmodelslt01" and Uri has "/models/"
| project TimeGenerated, OperationName, StatusText, AuthenticationType, RequesterObjectId, CallerIpAddress, ObjectKey
| order by TimeGenerated desc'

save atlas-inference-runs "ATLAS - Inference runs and duration" \
'ContainerAppConsoleLogs
| where ContainerAppName == "atlas-app" and Log has "\"event\": \"inference\""
| extend d = parse_json(Log)
| project TimeGenerated, DurationSeconds = todouble(d.duration_s), ModelVersion = tostring(d.model_version), Folds = tostring(d.folds), UserObjectId = tostring(d.user_object_id), Shape = tostring(d.shape)
| order by TimeGenerated desc'

save atlas-app-errors "ATLAS - App start-up, weight check and errors" \
'ContainerAppConsoleLogs
| where ContainerAppName == "atlas-app"
| where Log has_any ("fetch_weights", "ERROR", "Error", "Traceback")
| project TimeGenerated, RevisionName, Log
| order by TimeGenerated desc'

save atlas-registry-events "ATLAS - Container image pushes and pulls" \
'ContainerRegistryRepositoryEvents
| project TimeGenerated, OperationName, Repository, Tag, Digest, Identity, CallerIpAddress, ResultDescription
| order by TimeGenerated desc'

echo "== Saved queries (Log Analytics > log-atlas > Logs > Queries > category ATLAS)"
az monitor log-analytics workspace saved-search list -g $RG_MON --workspace-name $WS \
  --query "[?category=='ATLAS'].displayName" -o tsv
