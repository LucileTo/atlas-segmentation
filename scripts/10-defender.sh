#!/usr/bin/env bash
# ATLAS x Cloud - Steps 8.1 and 8.2: Microsoft Defender for Cloud.
#   on      free posture checks (secure score, Microsoft cloud security benchmark) + two paid plans:
#           Defender CSPM and Defender for Storage, without upload malware scanning (billed per GB)
#   off     both paid plans back to Free. RUN THIS BEFORE 20 JANUARY 2027 (free for 30 days, then billed)
#   status  every plan and its tier, score, open recommendations
# 'on' also lets Azure create 6 'Defender ...' roles on the subscription: run 11-posture-fixes.sh roles afterwards.
# Safe to run again. Usage (Cloud Shell, Bash):  bash scripts/10-defender.sh status
set -eo pipefail
SUB=$(az account show --query id -o tsv)
API="https://management.azure.com/subscriptions/$SUB/providers/Microsoft.Security"

plan() { # plan name, JSON properties
  az rest --method put --url "$API/pricings/$1?api-version=2024-01-01" --body "{\"properties\":$2}" -o none
}

status() {
  echo "== Paid plans that are ON (nothing listed = nothing to pay)"
  az rest --method get --url "$API/pricings?api-version=2024-01-01" \
    --query "value[?properties.pricingTier=='Standard' && name!='Discovery' && name!='FoundationalCspm'].{plan:name, subPlan:properties.subPlan, trialLeft:properties.freeTrialRemainingTime, extensionsOn:join(', ', properties.extensions[?isEnabled=='True'].name || \`[]\`)}" -o table
  echo "== Secure score"
  az rest --method get --url "$API/secureScores?api-version=2020-01-01" \
    --query "value[].{name:name, current:properties.score.current, max:properties.score.max}" -o table
  echo "== Open recommendations (Unhealthy)"
  az rest --method get --url "$API/assessments?api-version=2021-06-01" \
    --query "value[?properties.status.code=='Unhealthy'].{recommendation:properties.displayName, resource:properties.resourceDetails.Id}" -o json \
    | python3 -c "import json,sys; [print('-', r['recommendation'], '|', (r['resource'] or '').rstrip('/').split('/')[-1]) for r in json.load(sys.stdin) or []]"
}

case "${1:-}" in
  on)
    az provider register -n Microsoft.Security --wait
    # Left to itself, Defender CSPM switches on every extension; keep only what we have (registry, container app)
    plan CloudPosture '{"pricingTier":"Standard","extensions":[{"name":"ContainerRegistriesVulnerabilityAssessments","isEnabled":"True"},{"name":"ServerlessContainers","isEnabled":"True"},{"name":"AgentlessVmScanning","isEnabled":"False"},{"name":"AgentlessDiscoveryForKubernetes","isEnabled":"False"},{"name":"EntraPermissionsManagement","isEnabled":"False"},{"name":"AgentlessServerlessPosture","isEnabled":"False"},{"name":"SensitiveDataDiscovery","isEnabled":"False"}]}'
    plan StorageAccounts '{"pricingTier":"Standard","subPlan":"DefenderForStorageV2","extensions":[{"name":"OnUploadMalwareScanning","isEnabled":"False"},{"name":"SensitiveDataDiscovery","isEnabled":"False"}]}'
    status ;;
  off)
    plan CloudPosture '{"pricingTier":"Free"}'
    plan StorageAccounts '{"pricingTier":"Free"}'
    status ;;
  status) status ;;
  *) echo "Usage: $0 on | off | status"; exit 1 ;;
esac
