"""Download the model weights from Azure Blob Storage, check their SHA-256 and signature before the app starts.

Runs at container start (start.sh). Authentication: the app's user-assigned managed identity
(AZURE_CLIENT_ID), which only has Storage Blob Data Reader on the "models" container. No key, no SAS.
If the SHA-256 does not match the expected value, the script exits with an error and the app
does not start (weights integrity). The SHA-256 must also carry a valid RSA signature (weights
authenticity): the private key stays in Azure Key Vault, the public key is part of the image, so
changing the settings of the container app is not enough to serve other weights.

Environment variables:
  STORAGE_ACCOUNT  storage account name (e.g. statlasmodelslt01); if empty, use the local MODEL_ROOT as is
  MODEL_BLOB       blob path in the container (e.g. v1/nnunet_model.zip)
  MODEL_SHA256     expected SHA-256 of that blob (committed in the repo: models/v1.sha256)
  MODEL_SIGNATURE  base64 RSA signature (RS256) of that SHA-256 (committed in the repo: models/v1.sig)
  MODEL_CONTAINER  container name (default: models)
  MODEL_ROOT       where to unzip the model (default: /home/appuser/model)
  AZURE_CLIENT_ID  client ID of the user-assigned managed identity (set on the container app)
"""

import base64
import binascii
import hashlib
import os
import sys
import zipfile
from pathlib import Path

MODEL_ROOT = Path(os.environ.get("MODEL_ROOT", "/home/appuser/model"))

PUBLIC_KEY = Path(__file__).resolve().parent / "model-signing.pub.pem"


def fail(message):
    print(f"[fetch_weights] ERROR: {message}", file=sys.stderr, flush=True)
    sys.exit(1)


def check_signature(sha256_hex, signature_b64):
    """Stop unless the signature of this SHA-256 was made with the private key of the team."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, utils

    # The path is fixed on purpose: a setting of the container app must not be able to replace the key.
    if not PUBLIC_KEY.is_file():
        fail(f"Public key {PUBLIC_KEY.name} is missing from the image. The app will not start.")
    if not signature_b64:
        fail("MODEL_SIGNATURE is missing: the weights are not signed. The app will not start.")
    key = serialization.load_pem_public_key(PUBLIC_KEY.read_bytes())
    try:
        signature = base64.b64decode(signature_b64, validate=True)
        key.verify(signature, bytes.fromhex(sha256_hex), padding.PKCS1v15(), utils.Prehashed(hashes.SHA256()))
    except (InvalidSignature, binascii.Error):
        fail("Invalid signature: these weights were not approved by the team. The app will not start.")
    print("[fetch_weights] Signature verified (RSA, key held in Azure Key Vault)", flush=True)


def main():
    account = os.environ.get("STORAGE_ACCOUNT", "")
    if not account:
        if not any(MODEL_ROOT.rglob("plans.json")):
            fail(f"STORAGE_ACCOUNT is not set and no local model was found in {MODEL_ROOT}")
        print(f"[fetch_weights] Local mode: using the model already in {MODEL_ROOT}", flush=True)
        return

    blob_name = os.environ.get("MODEL_BLOB", "")
    expected = os.environ.get("MODEL_SHA256", "").strip().lower()
    if not blob_name or len(expected) != 64:
        fail("MODEL_BLOB and MODEL_SHA256 (64 hex characters) are required")

    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobClient

    credential = DefaultAzureCredential(managed_identity_client_id=os.environ.get("AZURE_CLIENT_ID"))
    blob = BlobClient(
        account_url=f"https://{account}.blob.core.windows.net",
        container_name=os.environ.get("MODEL_CONTAINER", "models"),
        blob_name=blob_name,
        credential=credential,
    )

    MODEL_ROOT.mkdir(parents=True, exist_ok=True)
    archive = MODEL_ROOT / "model.zip"
    digest = hashlib.sha256()
    print(f"[fetch_weights] Downloading {blob_name}", flush=True)
    with archive.open("wb") as out:
        for chunk in blob.download_blob(max_concurrency=4).chunks():
            digest.update(chunk)
            out.write(chunk)

    actual = digest.hexdigest()
    if actual != expected:
        archive.unlink(missing_ok=True)
        fail(f"SHA-256 mismatch for {blob_name}: expected {expected}, got {actual}. The app will not start.")
    print(f"[fetch_weights] SHA-256 verified: {actual}", flush=True)
    check_signature(actual, os.environ.get("MODEL_SIGNATURE", "").strip())

    with zipfile.ZipFile(archive) as zf:
        for member in zf.namelist():
            target = (MODEL_ROOT / member).resolve()
            if not target.is_relative_to(MODEL_ROOT.resolve()):
                fail(f"Unsafe path in archive: {member}")
        zf.extractall(MODEL_ROOT)
    archive.unlink()

    if not any(MODEL_ROOT.rglob("plans.json")):
        fail("No plans.json found in the archive: not an nnU-Net results folder")
    print("[fetch_weights] Model ready", flush=True)


if __name__ == "__main__":
    main()
