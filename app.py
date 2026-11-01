import streamlit as st
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
import tempfile
import os
import io
import base64
import html
import json
from PIL import Image
import torch
from monai.networks.nets import SegResNet
from monai.transforms import (
    Compose,
    LoadImaged,
    EnsureChannelFirstd,
    Orientationd,
    Spacingd,
    NormalizeIntensityd,
    DivisiblePadd
)

# --- CONFIGURATION DE LA PAGE ---
st.set_page_config(page_title="Inférence Segmentation IRM", layout="wide")
st.title("Inférence & Visualisation - Foie & Tumeur")

# --- CHEMIN DU MODÈLE À DÉFINIR ICI ---
WEIGHTS_PATH = "best_segresnet_2d.pth" 
# --------------------------------------

st.sidebar.header("Fichiers requis")
image_file = st.sidebar.file_uploader("Charger l'Image (.nii ou .nii.gz)", type=["nii", "gz"])

@st.cache_resource
def load_model(weights_path):
    """Charge le modèle 2D SegResNet en cache pour éviter de le recharger à chaque interaction"""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = SegResNet(
        spatial_dims=2,
        in_channels=1,
        out_channels=3,
        init_filters=32,
        dropout_prob=0.2
    ).to(device)
    
    # Chargement des poids
    model.load_state_dict(torch.load(weights_path, map_location=device))
    model.eval()
    return model, device

# Page autonome téléchargée par l'utilisateur : toutes les coupes y sont intégrées, aucun serveur n'est nécessaire
VIEWER_TEMPLATE = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Inférence - __TITLE__</title>
<style>
  body { margin: 0; padding: 16px; background: #111; color: #eee; font-family: sans-serif; }
  h1 { font-size: 18px; font-weight: normal; margin: 0 0 12px; }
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
<progress id="loading" value="0" max="1"></progress>
<div class="titles"><div>Image prétraitée</div><div>Prédiction (Foie=Vert, Tumeur=Rouge)</div><div>Superposition</div></div>
<canvas id="view"></canvas>
<div class="controls">
  <button id="prev" aria-label="Coupe précédente">⬅️</button>
  <input id="slider" type="range" min="0" value="0" step="1" aria-label="Coupe">
  <button id="next" aria-label="Coupe suivante">➡️</button>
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
  label.textContent = `Coupe ${current} / ${frames.length - 1}`;
  if (images[current]) ctx.drawImage(images[current], 0, 0);
}

// Toutes les coupes sont décodées à l'avance pour que le défilement soit instantané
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

def render_slice(img_slice, mask_slice):
    """Assemble côte à côte l'image, la prédiction et la superposition d'une coupe (img_slice déjà dans [0, 1])"""
    gray = np.stack([img_slice] * 3, axis=-1)

    pred = np.zeros_like(gray)
    overlay = gray.copy()
    # (classe, couleur, opacité) : mêmes couleurs que l'affichage de la page
    for label, color, alpha in [(1, (0.2, 0.8, 0.2), 0.35), (2, (1.0, 0.0, 0.0), 0.6)]:
        region = mask_slice == label
        pred[region] = color
        overlay[region] = (1 - alpha) * gray[region] + alpha * np.array(color)

    gap = np.full((gray.shape[0], 6, 3), 17 / 255)
    panels = np.hstack([gray, gap, pred, gap, overlay])
    return Image.fromarray((panels * 255).astype(np.uint8))

def build_viewer_html(img_volume, mask_volume, title, on_progress):
    """Crée la page HTML autonome contenant les 3 vues alignées de toutes les coupes"""
    # Contraste commun à tout le volume pour éviter que la luminosité change d'une coupe à l'autre
    low, high = np.percentile(img_volume, [0.5, 99.5])
    scaled = np.clip((img_volume - low) / (high - low), 0, 1)

    depth = img_volume.shape[2]
    frames = []
    for z in range(depth):
        # Rotation de 90° pour remettre l'image droite, comme dans la page
        frame = render_slice(np.rot90(scaled[:, :, z]), np.rot90(mask_volume[:, :, z]))
        buffer = io.BytesIO()
        frame.save(buffer, format="JPEG", quality=92, subsampling=0)
        frames.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
        on_progress(z + 1, depth)

    page = VIEWER_TEMPLATE.replace("__TITLE__", html.escape(title))
    return page.replace("__FRAMES__", json.dumps(frames)).encode("utf-8")

def run_inference(image_bytes, model, device, on_progress):
    """Exécute l'inférence sur le volume 3D, coupe par coupe"""
    pre_transforms = Compose([
        LoadImaged(keys=["image"]),
        EnsureChannelFirstd(keys=["image"]),
        Orientationd(keys=["image"], axcodes="RAS"),
        Spacingd(keys=["image"], pixdim=(1.0, 1.0, -1), mode=("bilinear",)),
        NormalizeIntensityd(keys="image", nonzero=True, channel_wise=True),
        DivisiblePadd(keys=["image"], k=16)
    ])
    
    with tempfile.NamedTemporaryFile(delete=False, suffix=".nii.gz") as tmp_img:
        tmp_img.write(image_bytes)
        img_path = tmp_img.name

    try:
        data = pre_transforms({"image": img_path})
    finally:
        # Nettoyage de l'image temporaire
        os.unlink(img_path)

    img_tensor = data["image"]
    
    _, H, W, D = img_tensor.shape
    pred_mask = np.zeros((H, W, D), dtype=np.uint8)
    
    with torch.no_grad():
        for z in range(D):
            slice_2d = img_tensor[..., z].unsqueeze(0).to(device)
            output = model(slice_2d)
            pred = torch.argmax(output, dim=1).squeeze().cpu().numpy()
            pred_mask[..., z] = pred
            on_progress(z + 1, D)
            
    return img_tensor.squeeze().numpy(), pred_mask


if image_file:
    if not os.path.exists(WEIGHTS_PATH):
        st.error(f"❌ Erreur : Le fichier de poids est introuvable au chemin indiqué : `{WEIGHTS_PATH}`. Veuillez vérifier la variable WEIGHTS_PATH dans le code.")
    else:
        # Chargement du modèle
        model, device = load_model(WEIGHTS_PATH)
        
        base_name = image_file.name.removesuffix(".gz").removesuffix(".nii")

        # Les résultats sont gardés dans la session : changer de coupe ne relance pas le calcul
        if st.session_state.get("results_file_id") != image_file.file_id:
            progress_bar = st.progress(0.0, text="Prétraitement de l'image...")

            # L'inférence occupe la première moitié de la barre, la création des images la seconde
            def inference_progress(done, total):
                progress_bar.progress(0.5 * done / total, text=f"Inférence : coupe {done} / {total}")

            def viewer_progress(done, total):
                progress_bar.progress(0.5 + 0.5 * done / total, text=f"Préparation du fichier : coupe {done} / {total}")

            img_volume, mask_volume = run_inference(image_file.getvalue(), model, device, inference_progress)
            viewer_html = build_viewer_html(img_volume, mask_volume, base_name, viewer_progress)
            progress_bar.empty()

            st.session_state.results = (img_volume, mask_volume, viewer_html)
            st.session_state.results_file_id = image_file.file_id

        img_volume, mask_volume, viewer_html = st.session_state.results

        st.success(f"Inférence terminée ! Dimensions du volume traité : {img_volume.shape}")

        # Le téléchargement ne relance pas la page (on_click="ignore")
        st.download_button(
            "⬇️ Télécharger la visionneuse (toutes les coupes)",
            data=viewer_html,
            file_name=f"{base_name}_visionneuse.html",
            mime="text/html",
            on_click="ignore"
        )
        st.caption("Double-cliquez sur le fichier téléchargé pour l'ouvrir dans votre navigateur, sans connexion : le défilement des coupes est instantané.")

        # --- INTERFACE DE VISUALISATION (NAVIGATION) ---
        z_max = img_volume.shape[2]
        
        # Sécurité : Initialisation de la coupe actuelle dans la session si elle n'existe pas ou si elle est hors limites (nouvelle image)
        if 'slice_idx' not in st.session_state or st.session_state.slice_idx >= z_max:
            st.session_state.slice_idx = z_max // 2

        # Fonctions pour les boutons de navigation
        def prev_slice():
            if st.session_state.slice_idx > 0:
                st.session_state.slice_idx -= 1

        def next_slice():
            if st.session_state.slice_idx < z_max - 1:
                st.session_state.slice_idx += 1

        # Mise en page des contrôles de navigation
        st.write("### Navigation dans les coupes")
        col_btn1, col_slider, col_btn2 = st.columns([1, 6, 1])
        
        with col_btn1:
            st.button("⬅️ Coupe préc.", on_click=prev_slice, use_container_width=True)
            
        with col_slider:
            # Le slider est lié à la variable de session
            st.session_state.slice_idx = st.slider(
                "Astuce : Cliquez sur la barre puis utilisez les flèches ⬅️ ➡️ de votre clavier pour scroller fluidement", 
                min_value=0, 
                max_value=z_max - 1, 
                value=st.session_state.slice_idx,
                label_visibility="visible",
                key="slider_z" # Clé unique pour Streamlit
            )
            
        with col_btn2:
            st.button("Coupe suiv. ➡️", on_click=next_slice, use_container_width=True)
        
        # Récupération de l'index actuel
        current_z = st.session_state.slice_idx
        
        # Rotation de 90° pour remettre l'image droite (standard affichage NIfTI)
        img_slice = np.rot90(img_volume[:, :, current_z])
        mask_slice = np.rot90(mask_volume[:, :, current_z])
        
        # Création des colonnes pour les 3 images
        col1, col2, col3 = st.columns(3)
        
        # Figure 1 : Image Seule
        fig1, ax1 = plt.subplots()
        ax1.imshow(img_slice, cmap="gray")
        ax1.axis("off")
        ax1.set_title(f"Image Prétraitée (Coupe {current_z})")
        col1.pyplot(fig1)
        
        # Figure 2 : Prédiction Seule
        fig2, ax2 = plt.subplots()
        cmap_mask = ListedColormap(['black', 'limegreen', 'red'])
        ax2.imshow(mask_slice, cmap=cmap_mask, vmin=0, vmax=2)
        ax2.axis("off")
        ax2.set_title("Prédiction (Foie=Vert, Tumeur=Rouge)")
        col2.pyplot(fig2)
        
        # Figure 3 : Superposition
        fig3, ax3 = plt.subplots()
        ax3.imshow(img_slice, cmap="gray")
        
        liver_mask = np.ma.masked_where(mask_slice != 1, mask_slice)
        ax3.imshow(liver_mask, cmap="Greens", alpha=0.3, vmin=0, vmax=1)
        
        tumor_mask = np.ma.masked_where(mask_slice != 2, mask_slice)
        ax3.imshow(tumor_mask, cmap="Reds", alpha=0.6, vmin=0, vmax=2)
        
        ax3.axis("off")
        ax3.set_title("Superposition (Overlay)")
        col3.pyplot(fig3)

else:
    st.info("Veuillez charger une image NIfTI dans le panneau de gauche.")