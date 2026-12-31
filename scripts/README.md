# ATLAS x Cloud — Azure scripts

Scripts that build the Azure side of the ATLAS project (liver and tumour segmentation served on Azure).
They are run from **Azure Cloud Shell (Bash)**, in this order. Each one can be run again safely:
it creates or updates resources and never deletes anything.

| Script | What it does | Plan tasks |
|---|---|---|
| `01-governance.sh` | Resource groups (France Central) with tags, Azure Policy (allowed locations = France Central on the subscription, deny untagged resources on data/monitor groups, inherit tags on the app group), action group and deletion alerts, budget, CanNotDelete locks | 1.1 – 1.6 |
| `02-storage.sh` | Storage account for the model weights (LRS, TLS 1.2, no anonymous access, no shared keys, versioning, 7-day soft delete) and private `models` container | 2.1 – 2.3 |
| `03-team-access.sh` | Invites the second team member (B2B guest), Contributor on the subscription (Owner until 24 December 2026), Storage Blob Data Contributor on `models`, adds her to alerts and budget | 0.3, 1.5, 1.6, 2.3 |
| `04-platform.sh` | Log Analytics workspace (30 days), virtual network, Container Apps environment inside the VNet, user-assigned identity of the app (read-only on `models`), storage access logs | 5.1, 5.2, 6.1 |
| `05-registry.sh` | Private container registry (ACR Basic), GitHub identity federated by OIDC (AcrPush), AcrPull for the app, registry logs | 4.2 |
| `06-deploy-app.sh` | Container App `atlas-app`: image by digest, managed identity, weights checked by SHA-256, scale to zero | 5.3 |
| `07-auth.sh` | Entra ID sign-in, Radiologist app role, assignment required, limited admin consent | 5.4 |
| `08-queries.sh` | Saved KQL queries (category ATLAS) | 6.2 |
| `09-private-network.sh` | NSGs on both subnets, private endpoint and private DNS zone for the weights (`prepare`), public access switched off (`lock`), temporary opening for one IP (`open-ip`) | 7.1, 7.2 |
| `10-defender.sh` | Microsoft Defender for Cloud: `on` (Defender CSPM + Defender for Storage, free for 30 days), `off` (**before 20 January 2027**), `status` (plans, secure score, recommendations) | 8.1, 8.2 |
| `11-posture-fixes.sh` | Acts on the Defender findings: security contact (`contact`), two dated registry exemptions (`exemptions`), removal of 5 unused Defender roles (`roles`), second member from Owner to Contributor (`member`), `status` | 8.1, 8.2 |
| `12-key-vault.sh` | Azure Key Vault with one RSA key that signs the SHA-256 of the weights: `create`, `sign <sha256>`, `status`. The private key never leaves the vault; the app checks the signature with the public key | 7.3 |
| `13-security-tests.sh` | Two test accounts with random passwords that are never shown (`accounts`), then the security tests: `owner` (anonymous visitor, HTTPS, policies) and `operator` (run while signed in as operator.test) | 0.5, 6.3 |

Usage:

```bash
ALERT_EMAIL=you@example.com bash scripts/01-governance.sh
bash scripts/02-storage.sh
MEMBER_EMAIL=... OWNER_EMAIL=... bash scripts/03-team-access.sh
bash scripts/04-platform.sh
bash scripts/05-registry.sh
bash scripts/09-private-network.sh prepare   # before 06 when rebuilding: the app reads the weights through it
bash scripts/06-deploy-app.sh
bash scripts/07-auth.sh
bash scripts/08-queries.sh
bash scripts/09-private-network.sh lock      # once the app has started and verified the weights
```

## Uploading new weights once the storage is locked (task 7.2)

1. Find the public IP of the computer that will upload (search "what is my IP").
2. Cloud Shell: `bash scripts/09-private-network.sh open-ip <IP>` and wait about a minute.
3. Portal, from that computer: `statlasmodelslt01` → Containers → `models` → Upload, folder `v2`,
   authentication "Microsoft Entra user account". Check the size, compute the SHA-256.
4. Cloud Shell: `bash scripts/09-private-network.sh lock` (removes the IP rule, public access off again).
5. Commit the SHA-256 in `models/v2.sha256`. Write down who opened, when and why.
6. Cloud Shell: `bash scripts/12-key-vault.sh sign <SHA-256>`, then commit the signature in `models/v2.sig`.
   Signing stays manual on purpose: it means that a person approved these weights.
7. Deploy with `06-deploy-app.sh`, setting `MODEL_BLOB`, `MODEL_SHA256` and `MODEL_SIGNATURE` for the new version.

Rules: no secret in any script, no patient image and no model weights in this repository
(weights only go to the private `models` container, see the upload procedure above; GitHub only holds their SHA-256).

Known limit: the lock on `rg-atlas-data` also blocks the deletion of the private endpoint in `rg-atlas-app`
(`ScopeLocked`, tested on 22 December 2026), so `az group delete` on `rg-atlas-app` fails. Do not try it with the lock
in place: it leaves the endpoint in a "Failed" state. To rebuild the app only, use `06` and `07` and keep the network.

Known limit: on the Azure free trial, alert e-mails are not delivered (alerts do fire and are visible in Azure Monitor → Alerts).
