# Model card: ATLAS liver and tumour segmentation (served version v1)

> **Research use only. Not a medical device.** Outputs must be checked by a radiologist and must not be used for diagnosis or treatment decisions.

## Intended use
- **Task:** 3D segmentation of the liver and of hepatocellular carcinoma (HCC) lesions on contrast-enhanced T1-weighted MRI.
- **Users:** researchers and students of the M2 Health & AI (Université Bourgogne Europe), through the ATLAS web app on Azure Container Apps, after Entra ID sign-in with the *Radiologist* app role.
- **Out of scope:** clinical use, other modalities (CT, non-contrast MRI), other organs, paediatric data.

## Model
| | |
|---|---|
| Framework | nnU-Net v2.5.1 (served with the same version as training) |
| Configuration | `3d_fullres`, trainer `nnUNetTrainer`, plans `nnUNetPlans` |
| Dataset ID | `Dataset501_ATLASClasses` (60 training cases) |
| Checkpoint | fold 1, `checkpoint_latest.pth`, epoch 60 (not a final checkpoint) |
| Input | 1 channel ("MRI"), NIfTI (`.nii.gz`) |
| Output labels | 0 background, 1 liver tissue, 2 tumour |
| Trained by | Mahsa Amini-Valashani, on the university GPU cluster (CCUB) |
| Served on | Azure Container Apps, France Central, CPU (4 vCPU, 8 GiB), test-time augmentation off |
| Weights | private Blob container `models/v1/`, SHA-256 `b89e8aba37917549e3c26edc887214e293060f56f1e6546c4c33a417fda1d0a7` (checked at every start-up) |

## Data
- **Training data:** ATLAS challenge (MICCAI 2023), contrast-enhanced T1 MRI of patients with HCC, CHU Dijon Bourgogne; licence CC BY-NC-SA, access on request. Data stay on the university cluster; they are never uploaded to Azure or GitHub.
- **Pre-training (variants under study):** OpenSwissHCC (licence to be checked before citing a variant that uses it).
- The ATLAS **test set** is never used for development, demos or cloud tests.

## Performance (validation, fold 1, 12 patients, reported by the training team)
| Structure | Mean Dice |
|---|---|
| Liver (label 1) | 0.911 |
| Tumour (label 2) | 0.704 |
| Whole liver (labels 1 + 2) | 0.951 |

Tumour Dice varies widely between patients (from 0.064 to 0.924): small or atypical lesions can be missed.

## Limitations
- Epoch-60 checkpoint of a single fold: no ensemble, not the final training.
- Small training set (60 cases, one centre): generalisation to other scanners or hospitals is unknown.
- CPU inference takes several minutes per volume.
- Volumes and tumour burden are computed from the automatic mask and inherit its errors.

## Data protection in the served app
- The uploaded MRI is processed in a temporary folder and deleted at the end; nothing is stored on Azure.
- Logs hold the duration, the volume shape, the model version and the user's Entra object ID, never the file name or image content.
- Users should only upload pseudonymised volumes.
