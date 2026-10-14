import streamlit as st
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
import tempfile
import os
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

@st.cache_data
def run_inference(image_path, _model, _device):
    """Exécute l'inférence sur le volume 3D, coupe par coupe"""
    pre_transforms = Compose([
        LoadImaged(keys=["image"]),
        EnsureChannelFirstd(keys=["image"]),
        Orientationd(keys=["image"], axcodes="RAS"),
        Spacingd(keys=["image"], pixdim=(1.0, 1.0, -1), mode=("bilinear",)),
        NormalizeIntensityd(keys="image", nonzero=True, channel_wise=True),
        DivisiblePadd(keys=["image"], k=16)
    ])
    
    data = {"image": image_path}
    data = pre_transforms(data)
    img_tensor = data["image"] 
    
    _, H, W, D = img_tensor.shape
    pred_mask = np.zeros((H, W, D), dtype=np.uint8)
    
    with torch.no_grad():
        for z in range(D):
            slice_2d = img_tensor[..., z].unsqueeze(0).to(_device)
            output = _model(slice_2d)
            pred = torch.argmax(output, dim=1).squeeze().cpu().numpy()
            pred_mask[..., z] = pred
            
    return img_tensor.squeeze().numpy(), pred_mask


if image_file:
    if not os.path.exists(WEIGHTS_PATH):
        st.error(f"❌ Erreur : Le fichier de poids est introuvable au chemin indiqué : `{WEIGHTS_PATH}`. Veuillez vérifier la variable WEIGHTS_PATH dans le code.")
    else:
        with st.spinner("Initialisation..."):
            with tempfile.NamedTemporaryFile(delete=False, suffix=".nii.gz") as tmp_img:
                tmp_img.write(image_file.getvalue())
                img_path = tmp_img.name

        # Chargement du modèle
        model, device = load_model(WEIGHTS_PATH)
        
        with st.spinner("Prétraitement et Inférence en cours... Cela peut prendre quelques secondes."):
            img_volume, mask_volume = run_inference(img_path, model, device)
            
        st.success(f"Inférence terminée ! Dimensions du volume traité : {img_volume.shape}")
        
        # Nettoyage de l'image temporaire
        os.unlink(img_path)
        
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