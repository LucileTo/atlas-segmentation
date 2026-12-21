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

st.set_page_config(page_title="ATLAS Liver – MRI segmentation", page_icon="static/favicon.png",
                   layout="wide", initial_sidebar_state="expanded")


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
    # Since PyTorch 2.6, torch.load only accepts plain weights by default; nnU-Net 2.5.1 checkpoints also
    # hold training metadata, so full loading is allowed here, and only here. This is safe because the only
    # checkpoint ever loaded is the one fetch_weights.py downloaded from our private storage and verified
    # against the SHA-256 committed in the repository (CVE-2025-32434 concerns untrusted files).
    os.environ["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
    try:
        predictor.initialize_from_trained_model_folder(str(folder), use_folds=folds,
                                                       checkpoint_name=CHECKPOINT_NAME)
    finally:
        os.environ.pop("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", None)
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


# --- Look and feel ---
# Base colours and font are in .streamlit/config.toml; this only styles the app's own blocks.
# Layout follows radiology viewers: dark shell, black viewport with corner annotations,
# toolbar above the image, findings panel on the right.
LIVER_RGB = (63, 203, 126)    # #3FCB7E
TUMOUR_RGB = (255, 84, 104)   # #FF5468

STYLE = """
<style>
  header[data-testid="stHeader"] { background: transparent; }
  .block-container { padding-top: 1.25rem; padding-bottom: 2rem; max-width: 1500px; }

  .atlas-topbar {
    display: flex; align-items: center; justify-content: space-between; gap: 16px;
    padding: 4px 0 16px; margin-bottom: 18px; border-bottom: 1px solid #27324A;
  }
  .atlas-brand { display: flex; align-items: center; gap: 12px; }
  .atlas-brand .name { font-size: 1.3rem; font-weight: 600; letter-spacing: -0.01em; line-height: 1.2; }
  .atlas-brand .sub { font-size: 0.87rem; color: #8E9AB3; line-height: 1.3; }
  .atlas-topbar .right { display: flex; align-items: center; gap: 14px; }
  .atlas-user { font-size: 0.85rem; color: #C9D3E3; white-space: nowrap; }
  .atlas-ruo {
    font-size: 0.8rem; color: #F2C46D; border: 1px solid rgba(242, 196, 109, 0.45);
    background: rgba(242, 196, 109, 0.08); padding: 5px 10px; border-radius: 4px; white-space: nowrap;
  }

  .atlas-viewport {
    position: relative; background: #000; border: 1px solid #27324A; border-radius: 6px;
    overflow: hidden; display: flex; align-items: center; justify-content: center;
  }
  .atlas-viewport img { display: block; width: 100%; max-height: 68vh; object-fit: contain; }
  .atlas-corner {
    position: absolute; font-size: 0.78rem; line-height: 1.45; color: #C9D3E3;
    font-variant-numeric: tabular-nums; text-shadow: 0 0 3px #000, 0 0 3px #000; pointer-events: none;
  }
  .atlas-corner.tl { top: 10px; left: 12px; }
  .atlas-corner.tr { top: 10px; right: 12px; text-align: right; }
  .atlas-corner.bl { bottom: 10px; left: 12px; }
  .atlas-corner.br { bottom: 10px; right: 12px; text-align: right; }
  .atlas-panels-titles {
    display: grid; grid-template-columns: repeat(3, 1fr); font-size: 0.8rem; color: #8E9AB3;
    text-align: center; margin: 0 0 6px;
  }

  .atlas-empty { min-height: 58vh; flex-direction: column; text-align: center; padding: 32px; }
  .atlas-empty .title { font-size: 1.05rem; font-weight: 500; color: #E4E9F2; margin: 14px 0 6px; }
  .atlas-empty .text { font-size: 0.9rem; color: #8E9AB3; max-width: 44ch; line-height: 1.5; }

  .atlas-panel { background: #182033; border: 1px solid #27324A; border-radius: 6px; padding: 14px 16px; }
  .atlas-panel h4 { font-size: 0.95rem; font-weight: 600; margin: 0 0 10px; padding: 0; }
  .atlas-panel + .atlas-panel { margin-top: 12px; }
  .atlas-seg { display: grid; grid-template-columns: 12px 1fr auto; align-items: baseline; gap: 4px 10px; }
  .atlas-seg .sw { width: 12px; height: 12px; border-radius: 3px; transform: translateY(1px); }
  .atlas-seg .label { font-size: 0.92rem; }
  .atlas-seg .val { font-size: 1.05rem; font-weight: 500; font-variant-numeric: tabular-nums; text-align: right; }
  .atlas-seg .val small { font-size: 0.78rem; font-weight: 400; color: #8E9AB3; margin-left: 3px; }
  .atlas-seg .note { grid-column: 2 / 4; font-size: 0.8rem; color: #8E9AB3; margin-bottom: 10px; }
  .atlas-seg + .atlas-kv { border-top: 1px solid #27324A; padding-top: 10px !important; }
  .atlas-kv { display: grid; grid-template-columns: auto 1fr; gap: 5px 12px; font-size: 0.85rem; margin: 0; padding: 0 !important; }
  .atlas-kv dt { color: #8E9AB3; margin: 0; padding: 0; white-space: nowrap; }
  .atlas-kv dd { margin: 0; padding: 0; text-align: right; font-variant-numeric: tabular-nums; }
  [data-testid="stSliderTickBarMin"], [data-testid="stSliderTickBarMax"] { display: none; }
  [data-testid="stSliderThumbValue"] { font-family: inherit; }
  .atlas-kv dd.nw { white-space: nowrap; }
  .atlas-tool-label { font-size: 0.85rem; color: #8E9AB3; text-align: right; }

  .atlas-steps { margin: 0; padding-left: 1.2rem; font-size: 0.88rem; color: #C9D3E3; line-height: 1.5; }
  .atlas-steps li + li { margin-top: 6px; }
  .atlas-side-note { font-size: 0.82rem; color: #8E9AB3; line-height: 1.5; margin: 0; }
  .atlas-side-note b { color: #C9D3E3; font-weight: 500; }

  @media (max-width: 720px) {
    .atlas-topbar { flex-direction: column; align-items: flex-start; }
    .atlas-ruo { white-space: normal; }
  }
</style>
"""

def svg_img(svg, size, alt=""):
    """Inline SVG as an <img> data URI (st.html removes raw <svg> elements)."""
    data = base64.b64encode(svg.strip().encode()).decode("ascii")
    return f'<img src="data:image/svg+xml;base64,{data}" width="{size}" height="{size}" alt="{alt}">'


BRAND_MARK = svg_img("""
<svg xmlns="http://www.w3.org/2000/svg" width="34" height="34" viewBox="0 0 34 34">
  <rect x="0.5" y="0.5" width="33" height="33" rx="7" fill="#000" stroke="#27324A"/>
  <path d="M7 14c2-5 9-7 15-6s6 4 4 8c-2 5-8 9-13 9-4 0-8-5-6-11z" fill="#3FCB7E" fill-opacity="0.85"/>
  <circle cx="18.5" cy="16" r="3.2" fill="#FF5468"/>
</svg>""", 34)

UPLOAD_ICON = svg_img("""
<svg xmlns="http://www.w3.org/2000/svg" width="56" height="56" viewBox="0 0 24 24" fill="none" stroke="#4FA3E0"
     stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">
  <path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>
</svg>""", 56)


def top_bar(user):
    signed_in = f'<span class="atlas-user">{html.escape(user["name"])}</span>' if user and user["name"] else ""
    st.html(f"""
    {STYLE}
    <div class="atlas-topbar">
      <div class="atlas-brand">
        {BRAND_MARK}
        <div>
          <div class="name">ATLAS Liver</div>
          <div class="sub">Automatic liver and tumour segmentation on contrast-enhanced T1 MRI</div>
        </div>
      </div>
      <div class="right">{signed_in}<div class="atlas-ruo">Research use only, not a medical device</div></div>
    </div>
    """)


# --- Viewer ---
VIEWER_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ATLAS Liver – __TITLE__</title>
<style>
  body { margin: 0; padding: 20px; background: #0E1320; color: #E4E9F2;
         font-family: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif; }
  header { display: flex; justify-content: space-between; align-items: baseline; gap: 16px; flex-wrap: wrap;
           border-bottom: 1px solid #27324A; padding-bottom: 12px; margin-bottom: 16px; }
  h1 { font-size: 18px; font-weight: 600; margin: 0; }
  h1 span { color: #8E9AB3; font-weight: 400; }
  .ruo { font-size: 12px; color: #F2C46D; border: 1px solid rgba(242,196,109,.45); padding: 4px 8px; border-radius: 4px; }
  .titles { display: grid; grid-template-columns: repeat(3, 1fr); text-align: center; font-size: 13px; color: #8E9AB3; margin-bottom: 6px; }
  .viewport { background: #000; border: 1px solid #27324A; border-radius: 6px; overflow: hidden; }
  canvas { display: block; width: 100%; height: auto; }
  .legend { display: flex; gap: 18px; font-size: 13px; color: #C9D3E3; margin-top: 10px; }
  .legend i { display: inline-block; width: 11px; height: 11px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }
  .controls { display: flex; align-items: center; gap: 12px; margin-top: 14px; }
  input[type=range] { flex: 1; min-width: 0; accent-color: #4FA3E0; }
  button { background: #182033; color: #E4E9F2; border: 1px solid #27324A; border-radius: 6px;
           padding: 6px 14px; font: inherit; cursor: pointer; }
  button:hover { border-color: #4FA3E0; }
  button:focus-visible, input:focus-visible { outline: 2px solid #4FA3E0; outline-offset: 2px; }
  #label { min-width: 110px; text-align: right; font-variant-numeric: tabular-nums; font-size: 14px; }
  progress { width: 100%; margin-bottom: 12px; accent-color: #4FA3E0; }
</style>
</head>
<body>
<header>
  <h1>ATLAS Liver <span>__TITLE__</span></h1>
  <div class="ruo">Research use only, not a medical device</div>
</header>
<progress id="loading" value="0" max="1"></progress>
<div class="titles"><div>MRI</div><div>Segmentation</div><div>Overlay</div></div>
<div class="viewport"><canvas id="view"></canvas></div>
<div class="legend"><span><i style="background:#3FCB7E"></i>Liver</span><span><i style="background:#FF5468"></i>Tumour</span></div>
<div class="controls">
  <button id="prev" aria-label="Previous slice">&lsaquo;</button>
  <input id="slider" type="range" min="0" value="0" step="1" aria-label="Slice">
  <button id="next" aria-label="Next slice">&rsaquo;</button>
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
let current = __START__;

function show(z) {
  current = Math.max(0, Math.min(frames.length - 1, z));
  slider.value = current;
  label.textContent = `Slice ${current + 1} / ${frames.length}`;
  if (images[current]) ctx.drawImage(images[current], 0, 0);
}

// Every slice is decoded in advance so that scrolling is instant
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


def overlay(gray_slice, mask_slice, liver, tumour, opacity=0.45, show_liver=True, show_tumour=True):
    """Coloured segments blended on a grey slice (values in [0, 1])."""
    rgb = np.stack([gray_slice] * 3, axis=-1)
    layers = []
    if show_liver:
        layers.append((liver, LIVER_RGB, opacity))
    if show_tumour:
        layers.append((tumour, TUMOUR_RGB, min(1.0, opacity + 0.2)))
    for value, color, alpha in layers:
        region = mask_slice == value
        rgb[region] = (1 - alpha) * rgb[region] + alpha * (np.array(color) / 255)
    return rgb


def labels_only(mask_slice, liver, tumour, show_liver=True, show_tumour=True):
    """Segments in colour on a black background."""
    rgb = np.zeros(mask_slice.shape + (3,))
    if show_liver:
        rgb[mask_slice == liver] = np.array(LIVER_RGB) / 255
    if show_tumour:
        rgb[mask_slice == tumour] = np.array(TUMOUR_RGB) / 255
    return rgb


def to_image(rgb):
    return Image.fromarray((rgb * 255).astype(np.uint8))


def render_slice(img_slice, mask_slice, liver, tumour, opacity=0.45, show_liver=True, show_tumour=True):
    """MRI, segmentation and overlay side by side (img_slice already in [0, 1])."""
    gray = np.stack([img_slice] * 3, axis=-1)
    seg = labels_only(mask_slice, liver, tumour, show_liver, show_tumour)
    over = overlay(img_slice, mask_slice, liver, tumour, opacity, show_liver, show_tumour)
    gap = np.zeros((gray.shape[0], 6, 3))
    return to_image(np.hstack([gray, gap, seg, gap, over]))


def jpeg_base64(image):
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=92, subsampling=0)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def build_viewer_html(scaled, mask, title, liver, tumour, start_slice):
    """Stand-alone HTML page with every slice embedded: opens offline, no server needed."""
    frames = [jpeg_base64(render_slice(scaled[z], mask[z], liver, tumour)) for z in range(scaled.shape[0])]
    page = VIEWER_TEMPLATE.replace("__TITLE__", html.escape(title)).replace("__START__", str(int(start_slice)))
    return page.replace("__FRAMES__", json.dumps(frames)).encode("utf-8")


def key_slice(mask, liver, tumour):
    """Slice with the largest tumour section (else liver section): where the viewer opens."""
    for value in (tumour, liver):
        per_slice = (mask == value).sum(axis=(1, 2))
        if per_slice.max() > 0:
            return int(per_slice.argmax())
    return mask.shape[0] // 2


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
user = current_user()
top_bar(user)

if REQUIRED_ROLE:
    # Defence in depth: the platform already requires sign-in; the app also checks the app role.
    if user is None or REQUIRED_ROLE not in user["roles"]:
        st.error(f"Access denied: the '{REQUIRED_ROLE}' application role is required. "
                 "Ask the project administrators to assign it to your account.", icon=":material/lock:")
        st.stop()

with st.sidebar:
    st.subheader("Study")
    # Changing the uploader key empties it: "Delete my results" also drops the uploaded file from memory
    st.session_state.setdefault("upload_key", 0)
    uploaded = st.file_uploader("Contrast-enhanced T1 MRI, 3D volume", type=["nii", "gz"],
                                key=f"upload_{st.session_state.upload_key}",
                                help=f"NIfTI file (.nii or .nii.gz), {MAX_UPLOAD_MB} MB maximum. "
                                     "Do not upload identifiable patient data.")
    st.html("""
    <p class="atlas-side-note"><b>Privacy.</b> The MRI is never stored: it is deleted as soon as the
    segmentation ends. Results stay in this browser session until you delete them.</p>
    """)
    if st.button("Delete my results", icon=":material/delete:", use_container_width=True):
        for key in ("results", "results_file_id", "slice_num"):
            st.session_state.pop(key, None)
        st.session_state.upload_key += 1
        st.rerun()
    st.divider()
    st.subheader("Model")
    st.html(f"""
    <dl class="atlas-kv">
      <dt>Network</dt><dd>nnU-Net v2</dd>
      <dt>Configuration</dt><dd>3d_fullres</dd>
      <dt>Version</dt><dd>{html.escape(MODEL_VERSION)}</dd>
      <dt>Test-time augmentation</dt><dd>{"On" if USE_MIRRORING else "Off"}</dd>
      <dt>Compute</dt><dd>CPU, {cpu_limit()} vCPU</dd>
    </dl>
    <p class="atlas-side-note" style="margin-top:12px">Trained on the ATLAS 2023 challenge data
    (MICCAI, CHU Dijon Bourgogne).</p>
    """)

if uploaded is None:
    col_view, col_info = st.columns([3, 1], gap="medium")
    with col_view:
        st.html(f"""
        <div class="atlas-viewport atlas-empty">
          {UPLOAD_ICON}
          <div class="title">No study loaded</div>
          <div class="text">Upload a contrast-enhanced T1 MRI (.nii or .nii.gz) in the Study panel on the left.
          Segmentation starts automatically.</div>
        </div>
        """)
    with col_info:
        st.html("""
        <div class="atlas-panel">
          <h4>How it works</h4>
          <ol class="atlas-steps">
            <li>Upload the MRI volume as a NIfTI file.</li>
            <li>nnU-Net segments the liver and tumours on CPU, in a few minutes.</li>
            <li>Review the slices and volumes, then download the mask or the offline viewer.</li>
          </ol>
        </div>
        <div class="atlas-panel">
          <h4>Legend</h4>
          <div class="atlas-seg">
            <span class="sw" style="background:#3FCB7E"></span><span class="label">Liver</span><span></span>
            <span class="sw" style="background:#FF5468"></span><span class="label">Tumour</span><span></span>
          </div>
        </div>
        """)
    st.stop()

if not uploaded.name.lower().endswith((".nii", ".nii.gz")):
    st.error("Only .nii and .nii.gz files are accepted. Export the MRI as NIfTI, then upload it again.",
             icon=":material/error:")
    st.stop()
if uploaded.size > MAX_UPLOAD_MB * 1024 * 1024:
    st.error(f"This file is larger than {MAX_UPLOAD_MB} MB. Upload a single 3D volume.", icon=":material/error:")
    st.stop()

try:
    predictor, folds, lock = load_predictor()
except FileNotFoundError as error:
    st.error(f"Model not available: {error}", icon=":material/error:")
    st.stop()
liver, tumour = label_ids(predictor.dataset_json)
base_name = uploaded.name.removesuffix(".gz").removesuffix(".nii")

if st.session_state.get("results_file_id") != uploaded.file_id:
    status = st.status("Segmenting the volume on CPU (this can take a few minutes)…", expanded=False)
    started = time.perf_counter()
    try:
        with lock:
            image, mask, spacing, mask_bytes = segment(uploaded.getvalue(), uploaded.name.lower(), predictor)
    except InvalidInput as error:
        status.update(label="Invalid file", state="error")
        st.error(str(error), icon=":material/error:")
        st.stop()
    duration = time.perf_counter() - started
    status.update(label="Preparing the viewer…")
    scaled = scale_volume(image).astype(np.float32)
    start = key_slice(mask, liver, tumour)
    viewer_page = build_viewer_html(scaled, mask, base_name, liver, tumour, start)
    status.update(label=f"Segmentation done in {duration:.0f} s", state="complete")

    log_event(duration_s=round(duration, 1), shape=list(image.shape), model_version=MODEL_VERSION,
              folds=[str(f) for f in folds], mirroring=USE_MIRRORING,
              user_object_id=user["object_id"] if user else None)

    voxel_ml = float(np.prod(spacing)) / 1000.0
    st.session_state.results = {
        "scaled": scaled, "mask": mask, "mask_bytes": mask_bytes, "viewer": viewer_page,
        "spacing": [float(s) for s in spacing], "key_slice": start, "duration": duration,
        "liver_ml": float((mask == liver).sum()) * voxel_ml,
        "tumour_ml": float((mask == tumour).sum()) * voxel_ml,
        "liver_slices": int(((mask == liver).sum(axis=(1, 2)) > 0).sum()),
        "tumour_slices": int(((mask == tumour).sum(axis=(1, 2)) > 0).sum()),
    }
    st.session_state.results_file_id = uploaded.file_id
    st.session_state.slice_num = start + 1

r = st.session_state.results
depth = r["scaled"].shape[0]
spacing = r["spacing"]          # (slice, row, column) order, in mm
organ_ml = r["liver_ml"] + r["tumour_ml"]
burden = 100 * r["tumour_ml"] / organ_ml if organ_ml else 0.0


def step_slice(delta):
    st.session_state.slice_num = int(np.clip(st.session_state.slice_num + delta, 1, depth))


def go_key_slice():
    st.session_state.slice_num = r["key_slice"] + 1


@st.fragment
def viewer():
    """Only this part reruns when the slice or the display settings change."""
    tools = st.columns([2.3, 2.1, 0.8, 2.2], gap="small", vertical_alignment="center")
    with tools[0]:
        mode = st.segmented_control("Display", ["Overlay", "Side by side"], default="Overlay",
                                    label_visibility="collapsed", key="view_mode") or "Overlay"
    with tools[1]:
        shown = st.pills("Segments shown", ["Liver", "Tumour"], selection_mode="multi",
                         default=["Liver", "Tumour"], label_visibility="collapsed", key="segments",
                         format_func=lambda name: f":green[●] {name}" if name == "Liver" else f":red[●] {name}")
    with tools[2]:
        st.html('<div class="atlas-tool-label">Opacity</div>')
    with tools[3]:
        opacity = st.slider("Segment opacity", 0.0, 1.0, 0.45, 0.05, key="opacity",
                            format="%.2f", label_visibility="collapsed")

    show_liver, show_tumour = "Liver" in shown, "Tumour" in shown
    z = st.session_state.slice_num - 1
    img_slice, mask_slice = r["scaled"][z], r["mask"][z]

    if mode == "Overlay":
        picture = to_image(overlay(img_slice, mask_slice, liver, tumour, opacity, show_liver, show_tumour))
        titles = ""
    else:
        picture = render_slice(img_slice, mask_slice, liver, tumour, opacity, show_liver, show_tumour)
        titles = '<div class="atlas-panels-titles"><div>MRI</div><div>Segmentation</div><div>Overlay</div></div>'

    pixel_cm2 = spacing[1] * spacing[2] / 100
    st.html(f"""
    {titles}
    <div class="atlas-viewport">
      <img src="data:image/jpeg;base64,{jpeg_base64(picture)}" alt="Slice {z + 1} of {depth}">
      <div class="atlas-corner tl">{html.escape(base_name)}<br>Model {html.escape(MODEL_VERSION)}</div>
      <div class="atlas-corner tr">Slice {z + 1} / {depth}</div>
      <div class="atlas-corner bl">Pixel {spacing[2]:.2f} × {spacing[1]:.2f} mm<br>Thickness {spacing[0]:.2f} mm</div>
      <div class="atlas-corner br">Liver {(mask_slice == liver).sum() * pixel_cm2:.1f} cm²<br>
        Tumour {(mask_slice == tumour).sum() * pixel_cm2:.1f} cm²</div>
    </div>
    """)

    nav = st.columns([1, 10, 1, 3], gap="small", vertical_alignment="center")
    nav[0].button("", icon=":material/chevron_left:", on_click=step_slice, args=(-1,),
                  use_container_width=True, help="Previous slice", key="prev_slice")
    nav[1].slider("Slice", 1, depth, key="slice_num", label_visibility="collapsed",
                  help="Click the bar, then use the arrow keys")
    nav[2].button("", icon=":material/chevron_right:", on_click=step_slice, args=(1,),
                  use_container_width=True, help="Next slice", key="next_slice")
    nav[3].button("Key slice", icon=":material/my_location:", on_click=go_key_slice,
                  use_container_width=True, help="Go to the slice with the largest tumour section")


col_view, col_info = st.columns([3, 1], gap="medium")

with col_view:
    viewer()

with col_info:
    tumour_note = f"On {r['tumour_slices']} slices" if r["tumour_slices"] else "No tumour detected"
    st.html(f"""
    <div class="atlas-panel">
      <h4>Findings</h4>
      <div class="atlas-seg">
        <span class="sw" style="background:#3FCB7E"></span><span class="label">Liver</span>
        <span class="val">{r['liver_ml']:,.0f}<small>mL</small></span>
        <span class="note">On {r['liver_slices']} slices</span>
        <span class="sw" style="background:#FF5468"></span><span class="label">Tumour</span>
        <span class="val">{r['tumour_ml']:,.1f}<small>mL</small></span>
        <span class="note">{tumour_note}</span>
      </div>
      <dl class="atlas-kv">
        <dt>Tumour burden</dt><dd>{burden:.1f} %</dd>
        <dt>Key slice</dt><dd>{r['key_slice'] + 1} / {depth}</dd>
      </dl>
    </div>
    <div class="atlas-panel">
      <h4>Study</h4>
      <dl class="atlas-kv">
        <dt>Slices</dt><dd>{depth}</dd>
        <dt>Matrix</dt><dd>{r['scaled'].shape[2]} × {r['scaled'].shape[1]}</dd>
        <dt>Voxel (mm)</dt><dd class="nw">{spacing[2]:.1f} × {spacing[1]:.1f} × {spacing[0]:.1f}</dd>
        <dt>Inference time</dt><dd>{r['duration']:.0f} s</dd>
      </dl>
    </div>
    """)
    st.write("")
    st.download_button("Download mask (.nii.gz)", r["mask_bytes"], f"{base_name}_mask.nii.gz",
                       "application/gzip", on_click="ignore", icon=":material/download:",
                       type="primary", use_container_width=True)
    st.download_button("Download viewer (.html)", r["viewer"], f"{base_name}_viewer.html",
                       "text/html", on_click="ignore", icon=":material/web:", use_container_width=True)
    st.caption("Volumes come from the automatic segmentation and must be checked by a radiologist. "
               "Tumour burden = tumour / (liver + tumour).")
