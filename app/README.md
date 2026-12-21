# ATLAS inference app (Azure Container Apps)

Streamlit app serving the nnU-Net v2 (`3d_fullres`) liver and tumour segmentation model on CPU.
Research use only, not a medical device.

| File | Role |
|---|---|
| `app.py` | Upload a NIfTI MRI, segment it, show volumes (liver, tumour, tumour burden), slice viewer, download the mask and an offline HTML viewer |
| `fetch_weights.py` | At start-up: downloads the model zip from Blob Storage with the managed identity, checks its SHA-256, unzips it. The app does not start if the hash does not match |
| `start.sh` | Entry point: `fetch_weights.py`, then Streamlit |
| `.streamlit/config.toml`, `static/` | Server settings and interface theme (dark radiology-viewer look). Fonts (IBM Plex Sans, SIL Open Font License) are served by the app itself: no call to Google Fonts or any other CDN, so no visitor IP address leaves the service |
| `Dockerfile` | `python:3.11-slim`, CPU-only PyTorch, pinned versions, non-root user, no weights or data in the image |

## Data handling
- The uploaded MRI is written to a temporary folder, segmented, then the folder is deleted. Nothing is stored on Azure.
- Results stay in the user's session memory only ("Delete my results" clears them).
- Logs: one JSON line per inference (duration, volume shape, model version, user object ID). No file name, no image content.

## Settings (environment variables, no secret)
| Variable | Example | Meaning |
|---|---|---|
| `STORAGE_ACCOUNT` | `statlasmodelslt01` | Empty = local mode (model already in `MODEL_ROOT`) |
| `MODEL_BLOB` | `v1/nnunet_model.zip` | Blob in the `models` container |
| `MODEL_SHA256` | value of `models/v1.sha256` | Expected hash of the blob |
| `AZURE_CLIENT_ID` | client ID of `id-atlas-api` | User-assigned managed identity |
| `MODEL_VERSION` | `v1` | Shown in the app and in the logs (canary) |
| `MODEL_FOLDS` | `0` | Empty = first fold found |
| `USE_MIRRORING` | `false` | Test-time augmentation (slower on CPU) |
| `REQUIRED_ROLE` | `Radiologist` | Entra app role checked by the app (empty locally) |

## Run locally
```bash
docker build -t atlas-app app/
docker run -p 8501:8501 -v /path/to/nnunet_results_folder:/home/appuser/model:ro atlas-app
```
