#!/usr/bin/env bash
# ATLAS x Cloud - Steps 7.1 and 7.2: the model weights are reachable only from our own network.
#   prepare     NSGs on both subnets, private endpoint (blob) in snet-pe, private DNS zone. No cut-off.
#   lock        public network access of the storage account switched off (run after checking the app)
#   open-ip IP  temporary: let ONE public IP in, to upload new weights from a team computer (7.2)
#   status      show the current state
# After an upload, run "lock" again: it removes every IP rule. Safe to run again.
# IP rules do not apply to Cloud Shell or other Azure services: upload from your own computer.
# Usage (Cloud Shell, Bash):  bash scripts/09-private-network.sh prepare
set -eo pipefail
LOC=francecentral; RG_APP=rg-atlas-app; RG_DATA=rg-atlas-data; VNET=vnet-atlas
SA=${SA:-statlasmodelslt01}; PE=pe-atlas-blob; ZONE=privatelink.blob.core.windows.net
ACA=10.10.0.0/23; PES=10.10.2.0/24
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"
SA_ID=$(az storage account show -n $SA -g $RG_DATA --query id -o tsv)

rule() { # nsg name priority direction access protocol source destination port
  az network nsg rule create -g $RG_APP --nsg-name "$1" -n "$2" --priority "$3" --direction "$4" \
    --access "$5" --protocol "$6" --source-address-prefixes "$7" --source-port-ranges '*' \
    --destination-address-prefixes "$8" --destination-port-ranges "$9" -o none
}

status() {
  az storage account show -n $SA -g $RG_DATA --query "{publicAccess:publicNetworkAccess || 'Enabled', default:networkRuleSet.defaultAction, bypass:networkRuleSet.bypass, ipRules:length(networkRuleSet.ipRules)}" -o table
  az network private-endpoint show -g $RG_APP -n $PE --query "{endpoint:name, state:privateLinkServiceConnections[0].privateLinkServiceConnectionState.status}" -o table
  az network private-dns record-set a list -g $RG_APP -z $ZONE --query "[].{name:name, ip:aRecords[0].ipv4Address}" -o table
  az network vnet subnet list -g $RG_APP --vnet-name $VNET --query "[].{subnet:name, nsg:networkSecurityGroup.id, pePolicies:privateEndpointNetworkPolicies}" -o table
}

prepare() {
  echo "== NSG of snet-pe: only the app subnet, only HTTPS"
  az network nsg create -g $RG_APP -n nsg-snet-pe -l $LOC --tags $TAGS -o none
  rule nsg-snet-pe allow-app-https 100 Inbound Allow Tcp $ACA $PES 443
  rule nsg-snet-pe deny-all-in 4096 Inbound Deny '*' '*' '*' '*'
  # Without this setting, an NSG is ignored by private endpoints
  az network vnet subnet update -g $RG_APP --vnet-name $VNET -n snet-pe \
    --network-security-group nsg-snet-pe --private-endpoint-network-policies NetworkSecurityGroupEnabled -o none

  echo "== NSG of snet-aca: outbound allow-list, no other way out to the Internet"
  N=nsg-snet-aca
  az network nsg create -g $RG_APP -n $N -l $LOC --tags $TAGS -o none
  rule $N allow-weights 100 Outbound Allow Tcp $ACA $PES 443
  rule $N allow-inside-subnet 110 Outbound Allow '*' $ACA $ACA '*'
  rule $N allow-entra-id 120 Outbound Allow Tcp $ACA AzureActiveDirectory 443
  rule $N allow-registry 130 Outbound Allow Tcp $ACA AzureContainerRegistry 443
  rule $N allow-registry-layers 140 Outbound Allow Tcp $ACA Storage.FranceCentral 443
  rule $N allow-ms-registry 150 Outbound Allow Tcp $ACA MicrosoftContainerRegistry 443
  rule $N allow-ms-registry-cdn 160 Outbound Allow Tcp $ACA AzureFrontDoor.FirstParty 443
  rule $N allow-monitor 170 Outbound Allow Tcp $ACA AzureMonitor 443
  rule $N allow-dns 180 Outbound Allow '*' $ACA 168.63.129.16 53
  rule $N deny-internet 4000 Outbound Deny '*' '*' Internet '*'
  az network vnet subnet update -g $RG_APP --vnet-name $VNET -n snet-aca --network-security-group $N -o none

  echo "== Private DNS zone, linked to $VNET"
  az network private-dns zone show -g $RG_APP -n $ZONE -o none 2>/dev/null \
    || az network private-dns zone create -g $RG_APP -n $ZONE --tags $TAGS -o none
  az network private-dns link vnet show -g $RG_APP -z $ZONE -n link-vnet-atlas -o none 2>/dev/null \
    || az network private-dns link vnet create -g $RG_APP -z $ZONE -n link-vnet-atlas \
         --virtual-network $VNET --registration-enabled false --tags $TAGS -o none

  echo "== Private endpoint of the weights storage"
  az network private-endpoint show -g $RG_APP -n $PE -o none 2>/dev/null \
    || az network private-endpoint create -g $RG_APP -n $PE -l $LOC --vnet-name $VNET --subnet snet-pe \
         --private-connection-resource-id "$SA_ID" --group-id blob --connection-name conn-atlas-blob \
         --nic-name nic-pe-atlas-blob --tags $TAGS -o none
  az network private-endpoint dns-zone-group create -g $RG_APP --endpoint-name $PE -n default \
    --private-dns-zone $ZONE --zone-name blob -o none
}

lock() {
  for ip in $(az storage account show -n $SA -g $RG_DATA --query "networkRuleSet.ipRules[].ipAddressOrRange" -o tsv); do
    az storage account network-rule remove -g $RG_DATA --account-name $SA --ip-address "$ip" -o none
  done
  az storage account update -n $SA -g $RG_DATA --public-network-access Disabled --default-action Deny --bypass None -o none
}

case "${1:-}" in
  prepare) prepare; status ;;
  lock) lock; status ;;
  open-ip) [ -n "${2:-}" ] || { echo "Usage: $0 open-ip <public IP>"; exit 1; }
    az storage account update -n $SA -g $RG_DATA --public-network-access Enabled --default-action Deny --bypass None -o none
    az storage account network-rule add -g $RG_DATA --account-name $SA --ip-address "$2" -o none
    status; echo "TEMPORARY OPENING: upload, then run: bash $0 lock" ;;
  status) status ;;
  *) echo "Usage: $0 prepare | lock | open-ip <IP> | status"; exit 1 ;;
esac
