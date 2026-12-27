# Model versions (weights are NOT in this repository)

The weights live in the private Azure Blob container `models` (storage account `statlasmodelslt01`,
Entra ID access only, versioning and soft delete on, every access logged). This folder only keeps their
SHA-256 fingerprints: the container checks the downloaded file against this value before starting
(`app/fetch_weights.py`) and refuses to start if it differs.

Each fingerprint is also signed with an RSA key held in Azure Key Vault (`scripts/12-key-vault.sh`). The signature
is kept next to it (`v1.sig`), and the container checks it with the public key built into its image.

| Version | Blob | Model | SHA-256 |
|---|---|---|---|
| v1 | `v1/ATLAS_nnUNet_Fold1_Epoch60(1).zip` (228,593,782 bytes) | nnU-Net v2.5.1, `Dataset501_ATLASClasses`, `nnUNetTrainer__nnUNetPlans__3d_fullres`, fold 1, `checkpoint_latest.pth` (epoch 60). Labels: 0 background, 1 liver_tissue, 2 tumour. Validation Dice on 12 patients: liver 0.911, tumour 0.704, whole liver 0.951 | `models/v1.sha256` |
