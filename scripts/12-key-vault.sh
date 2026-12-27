#!/usr/bin/env bash
# ATLAS x Cloud - Step 7.3: sign the model weights with a key held in Azure Key Vault.
# The SHA-256 proves that the file did not change; the signature also proves who approved it.
# The vault holds one RSA key and no secret (the project has none). The app never contacts the vault:
# it checks the signature with the public key built into its image.
#   create          vault, data role for the person running this, access logs, RSA key; prints the public key
#   sign <sha256>   signs that SHA-256, checks the result with openssl, prints the signature
#   status          read only
# Run by the Owner (create gives a role). Usage (Cloud Shell, Bash):  bash scripts/12-key-vault.sh create
set -eo pipefail

LOC=francecentral; RG=rg-atlas-data
KV=${KV:-kv-atlas-lt01}; KEY=model-signing
TAGS="project=atlas owner=team-atlas env=demo data-classification=health-pseudonymised"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

public_key() { rm -f "$TMP/pub.pem"; az keyvault key download --vault-name $KV -n $KEY -e PEM -f "$TMP/pub.pem" -o none; }

case "${1:-}" in
create)
  az provider register -n Microsoft.KeyVault --wait
  if ! az keyvault show -n $KV -g $RG -o none 2>/dev/null; then
    echo "== Vault $KV (Standard, Entra roles only, 7-day soft delete)"
    az keyvault create -n $KV -g $RG -l $LOC --sku standard --enable-rbac-authorization true \
      --retention-days 7 --tags $TAGS -o none
  fi
  ID=$(az keyvault show -n $KV -g $RG --query id -o tsv)
  echo "== Data role (being Owner does not allow using the key)"
  az role assignment create --assignee-object-id "$(az ad signed-in-user show --query id -o tsv)" \
    --assignee-principal-type User --role "Key Vault Crypto Officer" --scope "$ID" -o none
  echo "== Every use of the key logged in log-atlas"
  az monitor diagnostic-settings create -n diag-kv-atlas --resource "$ID" \
    --workspace "$(az monitor log-analytics workspace show -g rg-atlas-monitor -n log-atlas --query id -o tsv)" \
    --logs '[{"category":"AuditEvent","enabled":true}]' -o none
  echo "== RSA key, allowed to sign and verify only"
  for i in $(seq 1 12); do   # a new role takes a few minutes to apply
    COUNT=$(az keyvault key list --vault-name $KV --query "length([?name=='$KEY'])" -o tsv 2>/dev/null) && break
    [ "$i" = 12 ] && { echo "The role is not active yet: run create again in a few minutes"; exit 1; }
    sleep 20
  done
  # Never create it twice: a new version would not match the public key in the image
  [ "$COUNT" != 0 ] || az keyvault key create --vault-name $KV -n $KEY --kty RSA --size 3072 \
    --ops sign verify --expires 2027-06-30T00:00:00Z --tags $TAGS -o none
  public_key; echo "== Public key, to commit as app/model-signing.pub.pem"; cat "$TMP/pub.pem"
  ;;
sign)
  SHA=${2:-}; [[ "$SHA" =~ ^[0-9a-f]{64}$ ]] || { echo "Usage: $0 sign <64 hex characters>"; exit 1; }
  python3 -c 'import sys; sys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))' "$SHA" > "$TMP/digest"
  SIG=$(az keyvault key sign --vault-name $KV -n $KEY -a RS256 --digest "$(base64 -w0 "$TMP/digest")" \
    --query signature -o tsv | tr '_-' '/+' | tr -d '=\n')
  while [ $(( ${#SIG} % 4 )) -ne 0 ]; do SIG="$SIG="; done
  printf '%s' "$SIG" | base64 -d > "$TMP/sig"
  public_key
  openssl pkeyutl -verify -pubin -inkey "$TMP/pub.pem" -in "$TMP/digest" -sigfile "$TMP/sig" -pkeyopt digest:sha256
  echo "== Signature, to commit as models/<version>.sig"; echo "$SIG"
  ;;
status)
  az keyvault show -n $KV -g $RG --query "{name:name, location:location, sku:properties.sku.name, rbac:properties.enableRbacAuthorization, softDeleteDays:properties.softDeleteRetentionInDays}" -o table
  az keyvault key show --vault-name $KV -n $KEY --query "{key:key.kid, type:key.kty, operations:join(' ',key.keyOps), expires:attributes.expires}" -o yaml
  ;;
*) echo "Usage: $0 create | sign <sha256> | status"; exit 1;;
esac
