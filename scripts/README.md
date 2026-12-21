# ATLAS x Cloud — Azure scripts

Scripts that build the Azure side of the ATLAS project (liver and tumour segmentation served on Azure).
They are run from **Azure Cloud Shell (Bash)**, in this order. Each one can be run again safely:
it creates or updates resources and never deletes anything.

| Script | What it does | Plan tasks |
|---|---|---|
| `01-governance.sh` | Resource groups (France Central) with tags, Azure Policy (allowed locations = France Central on the subscription, deny untagged resources on data/monitor groups, inherit tags on the app group), action group and deletion alerts, budget, CanNotDelete locks | 1.1 – 1.6 |
| `02-storage.sh` | Storage account for the model weights (LRS, TLS 1.2, no anonymous access, no shared keys, versioning, 7-day soft delete) and private `models` container | 2.1 – 2.3 |
| `03-team-access.sh` | Invites the second team member (B2B guest), Owner on the subscription, Storage Blob Data Contributor on `models`, adds her to alerts and budget | 0.3, 1.5, 1.6, 2.3 |
| `04-platform.sh` | Log Analytics workspace (30 days), virtual network, Container Apps environment inside the VNet, user-assigned identity of the app (read-only on `models`), storage access logs | 5.1, 5.2, 6.1 |

Usage:

```bash
ALERT_EMAIL=you@example.com bash scripts/01-governance.sh
bash scripts/02-storage.sh
MEMBER_EMAIL=... OWNER_EMAIL=... bash scripts/03-team-access.sh
bash scripts/04-platform.sh
```

Rules: no secret in any script, no patient image and no model weights in this repository
(weights go to the private `models` container, through a GitHub release if needed).

Known limit: on the Azure free trial, alert e-mails are not delivered (alerts do fire and are visible in Azure Monitor → Alerts).
