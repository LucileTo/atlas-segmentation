"""ATLAS liver and tumour segmentation: Streamlit inference app (nnU-Net v2, CPU).

Research use only, not a medical device.

Data handling:
- The uploaded MRI is written to a temporary folder, segmented, then the folder is deleted.
  Nothing is stored on Azure; results live only in the user's browser session (RAM).
- Logs contain no file name and no image content: only duration, volume shape,
  model version and the user's Entra object ID (audit trail).
"""

import base64
import html
import io
import json
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import streamlit as st
import torch
from PIL import Image

from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor

# --- Settings (environment variables, no secret) ---
MODEL_ROOT = Path(os.environ.get("MODEL_ROOT", "/home/appuser/model"))
MODEL_VERSION = os.environ.get("MODEL_VERSION", "v1")
MODEL_FOLDS = os.environ.get("MODEL_FOLDS", "")            # e.g. "0" or "0,1"; empty = first fold found
CHECKPOINT_NAME = os.environ.get("CHECKPOINT_NAME", "checkpoint_final.pth")
USE_MIRRORING = os.environ.get("USE_MIRRORING", "false").lower() == "true"   # test-time augmentation
REQUIRED_ROLE = os.environ.get("REQUIRED_ROLE", "")         # e.g. "Radiologist" on Azure; empty locally
MAX_UPLOAD_MB = 200

st.set_page_config(page_title="ATLAS liver segmentation", layout="wide")


# --- Authentication (Entra ID, through Container Apps built-in authentication) ---
def current_user():
    """Read the identity injected by Container Apps authentication (X-MS-CLIENT-PRINCIPAL header)."""
    headers = st.context.headers
    raw = headers.get("X-Ms-Client-Principal")
    if not raw:
        return None
    principal = json.loads(base64.b64decode(raw))
    claims = principal.get("claims", [])
    role_type = principal.get("role_typ", "roles")
    return {
        "name": headers.get("X-Ms-Client-Principal-Name", ""),
        "object_id": headers.get("X-Ms-Client-Principal-Id", ""),
        "roles": {c["val"] for c in claims if c.get("typ") in (role_type, "roles")},
    }


user = current_user()
if REQUIRED_ROLE:
    # Defence in depth: the platform already requires sign-in; the app also checks the app role.
    if user is None or REQUIRED_ROLE not in user["roles"]:
        st.error(f"Access denied: the '{REQUIRED_ROLE}' application role is required.")
        st.stop()


# --- Model ---
def cpu_limit():
    """Number of vCPUs given to the container (cgroup v2), not the host's CPU count."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return os.cpu_count() or 1


def find_model_folder(root: Path) -> Path:
    """The nnU-Net results folder is the one holding plans.json and dataset.json."""
    for plans in sorted(root.rglob("plans.json")):
        if (plans.parent / "dataset.json").exists():
            return plans.parent
    raise FileNotFoundError(f"No nnU-Net model folder (plans.json + dataset.json) under {root}")


@st.cache_resource
def load_predictor():
    torch.set_num_threads(cpu_limit())
    folder = find_model_folder(MODEL_ROOT)
    if MODEL_FOLDS:
        folds = tuple(f if f == "all" else int(f) for f in MODEL_FOLDS.split(","))
    else:
        found = sorted(p.name.removeprefix("fold_") for p in folder.glob("fold_*")
                       if (p / CHECKPOINT_NAME).exists())
        if not found:
            raise FileNotFoundError(f"No fold_*/{CHECKPOINT_NAME} in {folder}")
        folds = (found[0] if found[0] == "all" else int(found[0]),)

    predictor = nnUNetPredictor(
        tile_step_size=0.5,
        use_gaussian=True,
        use_mirroring=USE_MIRRORING,
        perform_everything_on_device=False,
        device=torch.device("cpu"),
        verbose=False,
        allow_tqdm=False,
    )
    predictor.initialize_from_trained_model_folder(str(folder), use_folds=folds,
                                                   checkpoint_name=CHECKPOINT_NAME)
    # One inference at a time: a 3D volume uses several GB of RAM on CPU.
    return predictor, folds, threading.Lock()


def label_ids(dataset_json):
    """Find the liver and tumour label values in dataset.json (defaults: 1 and 2)."""
    liver, tumour = 1, 2
    for name, value in dataset_json.get("labels", {}).items():
        if isinstance(value, int):
            if "liver" in name.lower():
                liver = value
            elif any(k in name.lower() for k in ("tum", "lesion", "hcc")):
                tumour = value
    return liver, tumour


# --- Viewer (adapted from the SegResNet app) ---
VIEWER_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Segmentation - __TITLE__</title>
<style>
  body { margin: 0; padding: 16px; background: #111; color: #eee; font-family: sans-serif; }
  h1 { font-size: 18px; font-weight: normal; margin: 0 0 12px; }
  p { font-size: 13px; color: #aaa; margin: 0 0 12px; }
  .titles { display: grid; grid-template-columns: repeat(3, 1fr); text-align: center; font-size: 14px; margin-bottom: 6px; }
  canvas { display: block; width: 100%; height: auto; }
  .controls { display: flex; align-items: center; gap: 12px; margin-top: 12px; }
  input[type=range] { flex: 1; min-width: 0; }
  button { padding: 6px 12px; }
  #label { min-width: 110px; text-align: right; }
  progress { width: 100%; margin-bottom: 12px; }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<p>Research use only, not a medical device.</p>
<progress id="loading" value="0" max="1"></progress>
<div class="titles"><div>MRI</div><div>Prediction (liver = green, tumour = red)</div><div>Overlay</div></div>
<canvas id="view"></canvas>
<div class="controls">
  <button id="prev" aria-label="Previous slice">&larr;</button>
  <input id="slider" type="range" min="0" value="0" step="1" aria-label="Slice">
  <button id="next" aria-label="Next slice">&rarr;</button>
  <span id="label"></span>
</div>
<script>
const frames = __FRAMES__;
const images = [];
const canvas = document.getElementById("view");
const ctx = canvas.getContext("2d");
const slider = document.getElementById("slider");
const label = document.getElementById("label");
const loading = document.getElementById("loading");
slider.max = frames.length - 1;
loading.max = frames.length;
let current = Math.floor(frames.length / 2);

function show(z) {
  current = Math.max(0, Math.min(frames.length - 1, z));
  slider.value = current;
  label.textContent = `Slice ${current} / ${frames.length - 1}`;
  if (images[current]) ctx.drawImage(images[current], 0, 0);
}

async function preload() {
  const first = current;
  const order = [first, ...[...frames.keys()].filter((z) => z !== first)];
  for (const [done, z] of order.entries()) {
    const img = new Image();
    img.src = "data:image/jpeg;base64," + frames[z];
    await img.decode();
    images[z] = img;
    if (done === 0) { canvas.width = img.width; canvas.height = img.height; }
    loading.value = done + 1;
    if (z === current) show(current);
  }
  loading.hidden = true;
}

slider.addEventListener("input", () => show(Number(slider.value)));
document.getElementById("prev").addEventListener("click", () => show(current - 1));
document.getElementById("next").addEventListener("click", () => show(current + 1));
document.addEventListener("keydown", (e) => {
  if (e.key === "ArrowLeft" || e.key === "ArrowDown") { e.preventDefault(); show(current - 1); }
  if (e.key === "ArrowRight" || e.key === "ArrowUp") { e.preventDefault(); show(current + 1); }
});
canvas.addEventListener("wheel", (e) => { e.preventDefault(); show(current + Math.sign(e.deltaY)); }, { passive: false });
show(current);
preload();
</script>
</body>
</html>
"""


def scale_volume(volume):
    """Same contrast for the whole volume, so brightness does not change between slices."""
    low, high = np.percentile(volume, [0.5, 99.5])
    return np.clip((volume - low) / max(high - low, 1e-6), 0, 1)


def render_slice(img_slice, mask_slice, liver, tumour):
    """MRI, prediction and overlay side by side (img_slice already in [0, 1])."""
    gray = np.stack([img_slice] * 3, axis=-1)
    pred = np.zeros_like(gray)
    overlay = gray.copy()
    for value, color, alpha in [(liver, (0.2, 0.8, 0.2), 0.35), (tumour, (1.0, 0.0, 0.0), 0.6)]:
        region = mask_slice == value
        pred[region] = color
        overlay[region] = (1 - alpha) * gray[region] + alpha * np.array(color)
    gap = np.full((gray.shape[0], 6, 3), 17 / 255)
    return Image.fromarray((np.hstack([gray, gap, pred, gap, overlay]) * 255).astype(np.uint8))


def build_viewer_html(scaled, mask, title, liver, tumour):
    """Stand-alone HTML page with every slice embedded: opens offline, no server needed."""
    frames = []
    for z in range(scaled.shape[0]):
        buffer = io.BytesIO()
        render_slice(scaled[z], mask[z], liver, tumour).save(buffer, format="JPEG", quality=92, subsampling=0)
        frames.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
    page = VIEWER_TEMPLATE.replace("__TITLE__", html.escape(title))
    return page.replace("__FRAMES__", json.dumps(frames)).encode("utf-8")


# --- Inference ---
class InvalidInput(ValueError):
    pass


def segment(file_bytes, file_name, predictor):
    """Run nnU-Net on one uploaded volume. Everything written to disk is deleted on return."""
    reader = predictor.plans_manager.image_reader_writer_class()
    expected_channels = len(predictor.dataset_json["channel_names"])
    suffix = ".nii.gz" if file_name.endswith(".gz") else ".nii"

    with tempfile.TemporaryDirectory(prefix="atlas-") as tmp:
        image_path = os.path.join(tmp, "image_0000" + suffix)
        Path(image_path).write_bytes(file_bytes)
        try:
            image, properties = reader.read_images([image_path])
        except Exception as error:
            raise InvalidInput("The file is not a readable NIfTI image.") from error
        if image.ndim != 4 or image.shape[0] != expected_channels or min(image.shape[1:]) < 8:
            raise InvalidInput(f"A single 3D volume is expected; got an array of shape {image.shape}.")

        segmentation = predictor.predict_single_npy_array(image, properties, None, None, False)

        mask_path = os.path.join(tmp, "mask.nii.gz")
        reader.write_seg(segmentation, mask_path, properties)   # geometry only, no free-text header
        mask_bytes = Path(mask_path).read_bytes()
    # The temporary folder (uploaded MRI + mask file) no longer exists here.
    return image[0], segmentation.astype(np.uint8), properties["spacing"], mask_bytes


def log_event(**fields):
    """One JSON line on stdout, collected by Log Analytics (ContainerAppConsoleLogs)."""
    print(json.dumps({"event": "inference", **fields}), flush=True)


# --- Page ---
st.title("ATLAS - Liver and tumour segmentation (contrast T1 MRI)")
st.warning("Research use only, not a medical device. Do not upload identifiable patient data.")

with st.sidebar:
    if user:
        st.caption(f"Signed in as {user['name']}")
    st.caption(f"Model: nnU-Net v2 3d_fullres, version {MODEL_VERSION}")
    uploaded = st.file_uploader(f"MRI volume (.nii or .nii.gz, max {MAX_UPLOAD_MB} MB)", type=["nii", "gz"])
    if st.button("Delete my results"):
        for key in ("results", "results_file_id"):
            st.session_state.pop(key, None)
        st.rerun()

if uploaded is None:
    st.info("Upload a contrast-enhanced T1 MRI volume (NIfTI) in the left panel.")
    st.stop()

if not uploaded.name.lower().endswith((".nii", ".nii.gz")):
    st.error("Only .nii and .nii.gz files are accepted.")
    st.stop()
if uploaded.size > MAX_UPLOAD_MB * 1024 * 1024:
    st.error(f"File larger than {MAX_UPLOAD_MB} MB.")
    st.stop()

try:
    predictor, folds, lock = load_predictor()
except FileNotFoundError as error:
    st.error(f"Model not available: {error}")
    st.stop()
liver, tumour = label_ids(predictor.dataset_json)
base_name = uploaded.name.removesuffix(".gz").removesuffix(".nii")

if st.session_state.get("results_file_id") != uploaded.file_id:
    status = st.status("Segmenting the volume on CPU (this can take a few minutes)...", expanded=False)
    started = time.perf_counter()
    try:
        with lock:
            image, mask, spacing, mask_bytes = segment(uploaded.getvalue(), uploaded.name.lower(), predictor)
    except InvalidInput as error:
        status.update(label="Invalid file", state="error")
        st.error(str(error))
        st.stop()
    duration = time.perf_counter() - started
    status.update(label="Preparing the viewer...")
    scaled = scale_volume(image)
    viewer = build_viewer_html(scaled, mask, base_name, liver, tumour)
    status.update(label=f"Done in {duration:.0f} s", state="complete")

    log_event(duration_s=round(duration, 1), shape=list(image.shape), model_version=MODEL_VERSION,
              folds=[str(f) for f in folds], mirroring=USE_MIRRORING,
              user_object_id=user["object_id"] if user else None)

    voxel_ml = float(np.prod(spacing)) / 1000.0
    liver_ml = float((mask == liver).sum()) * voxel_ml
    tumour_ml = float((mask == tumour).sum()) * voxel_ml
    st.session_state.results = {
        "scaled": scaled, "mask": mask, "mask_bytes": mask_bytes, "viewer": viewer,
        "liver_ml": liver_ml, "tumour_ml": tumour_ml, "duration": duration,
    }
    st.session_state.results_file_id = uploaded.file_id

r = st.session_state.results
burden = 100 * r["tumour_ml"] / (r["liver_ml"] + r["tumour_ml"]) if r["liver_ml"] + r["tumour_ml"] else 0.0

c1, c2, c3, c4 = st.columns(4)
c1.metric("Liver volume", f"{r['liver_ml']:.0f} mL")
c2.metric("Tumour volume", f"{r['tumour_ml']:.1f} mL")
c3.metric("Tumour burden", f"{burden:.1f} %", help="Tumour volume / (liver + tumour volume)")
c4.metric("Inference time", f"{r['duration']:.0f} s")

depth = r["scaled"].shape[0]
z = st.slider("Slice (click the bar, then use the arrow keys)", 0, depth - 1, depth // 2)
st.image(render_slice(r["scaled"][z], r["mask"][z], liver, tumour),
         caption="MRI | Prediction (liver = green, tumour = red) | Overlay", use_container_width=True)

d1, d2 = st.columns(2)
d1.download_button("Download the mask (.nii.gz)", r["mask_bytes"], f"{base_name}_mask.nii.gz",
                   "application/gzip", on_click="ignore")
d2.download_button("Download the offline viewer (.html)", r["viewer"], f"{base_name}_viewer.html",
                   "text/html", on_click="ignore")
