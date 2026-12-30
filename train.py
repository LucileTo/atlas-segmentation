import os
import glob
import torch
from monai.data import (
    DataLoader,
    CacheDataset,
    list_data_collate,
)
from monai.transforms import (
    Compose,
    LoadImaged,
    EnsureChannelFirstd,
    Spacingd,
    Orientationd,
    NormalizeIntensityd,
    SpatialPadd,
    RandCropByPosNegLabeld,
    RandFlipd,
    RandRotate90d,
    SqueezeDimd,
    EnsureTyped,
)
from monai.networks.nets import SegResNet
from monai.losses import DiceCELoss
from monai.metrics import DiceMetric
from monai.utils import set_determinism

def main():
    set_determinism(seed=42)
    
    # 1. Chemins des données
    data_dir = "/beegfs/data/work/c-2iia/lt407392/dataset/atlas-train-dataset/train/"
    images_dir = os.path.join(data_dir, "imagesTr")
    labels_dir = os.path.join(data_dir, "labelsTr")
    
    # Récupération des paires image/label
    image_files = sorted(glob.glob(os.path.join(images_dir, "im*.nii.gz")))
    
    data_dicts = []
    for img_path in image_files:
        basename = os.path.basename(img_path)
        idx = basename.replace("im", "").replace(".nii.gz", "")
        lbl_path = os.path.join(labels_dir, f"lb{idx}.nii.gz")
        
        if os.path.exists(lbl_path):
            data_dicts.append({"image": img_path, "label": lbl_path})
            
    print(f"Trouvé {len(data_dicts)} paires image/label.")

    # Séparation Entraînement/Validation (les 10 derniers pour la validation)
    train_files, val_files = data_dicts[:-10], data_dicts[-10:]

    # 2. Transformations (AVEC CORRECTIONS)
    crop_size = (256, 256, 1)

    train_transforms = Compose([
        LoadImaged(keys=["image", "label"]),
        EnsureChannelFirstd(keys=["image", "label"]),
        Orientationd(keys=["image", "label"], axcodes="RAS"),
        
        # --- CORRECTION 1 : Uniformisation de la taille physique des pixels ---
        Spacingd(
            keys=["image", "label"], 
            pixdim=(1.0, 1.0, -1), # X=1mm, Y=1mm, Z d'origine conservé (-1)
            mode=("bilinear", "nearest") # Doux pour l'image, strict pour le masque
        ),
        
        NormalizeIntensityd(keys="image", nonzero=True, channel_wise=True),
        
        # --- CORRECTION 2 : Padding de sécurité ---
        # Garantit que les dimensions X et Y fassent au moins 256
        SpatialPadd(keys=["image", "label"], spatial_size=(256, 256, -1)),
        
        # Crop aléatoire 2D (Z=1) centré sur les labels
        RandCropByPosNegLabeld(
            keys=["image", "label"],
            label_key="label",
            spatial_size=crop_size,
            pos=2,
            neg=1,
            num_samples=4,
            image_key="image",
            image_threshold=0,
        ),
        
        # Conversion 3D -> 2D
        SqueezeDimd(keys=["image", "label"], dim=-1),
        RandFlipd(keys=["image", "label"], spatial_axis=0, prob=0.5),
        RandRotate90d(keys=["image", "label"], prob=0.5),
        EnsureTyped(keys=["image", "label"]),
    ])

    val_transforms = Compose([
        LoadImaged(keys=["image", "label"]),
        EnsureChannelFirstd(keys=["image", "label"]),
        Orientationd(keys=["image", "label"], axcodes="RAS"),
        
        # Les mêmes corrections doivent être appliquées en validation
        Spacingd(keys=["image", "label"], pixdim=(1.0, 1.0, -1), mode=("bilinear", "nearest")),
        NormalizeIntensityd(keys="image", nonzero=True, channel_wise=True),
        SpatialPadd(keys=["image", "label"], spatial_size=(256, 256, -1)),
        
        RandCropByPosNegLabeld(
            keys=["image", "label"],
            label_key="label",
            spatial_size=crop_size,
            pos=1,
            neg=0,
            num_samples=1,
            image_key="image",
        ),
        SqueezeDimd(keys=["image", "label"], dim=-1),
        EnsureTyped(keys=["image", "label"]),
    ])

    # 3. Datasets et DataLoaders
    train_ds = CacheDataset(data=train_files, transform=train_transforms, cache_rate=1.0)
    train_loader = DataLoader(train_ds, batch_size=8, shuffle=True, num_workers=4, collate_fn=list_data_collate)

    val_ds = CacheDataset(data=val_files, transform=val_transforms, cache_rate=1.0)
    val_loader = DataLoader(val_ds, batch_size=4, num_workers=2, collate_fn=list_data_collate)

    # 4. Modèle, Fonction de perte et Optimiseur
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    
    model = SegResNet(
        spatial_dims=2,
        in_channels=1,
        out_channels=3, # 0=Background, 1=Liver, 2=Tumor
        init_filters=32,
        dropout_prob=0.2
    ).to(device)

    loss_function = DiceCELoss(to_onehot_y=True, softmax=True, include_background=False)
    optimizer = torch.optim.Adam(model.parameters(), 1e-4)
    dice_metric = DiceMetric(include_background=False, reduction="mean")

    # 5. Boucle d'entraînement
    max_epochs = 100
    best_metric = -1
    best_metric_epoch = -1

    for epoch in range(max_epochs):
        print(f"Epoch {epoch + 1}/{max_epochs}")
        model.train()
        epoch_loss = 0
        step = 0
        
        for batch_data in train_loader:
            step += 1
            inputs, labels = batch_data["image"].to(device), batch_data["label"].to(device)
            
            optimizer.zero_grad()
            outputs = model(inputs)
            loss = loss_function(outputs, labels)
            loss.backward()
            optimizer.step()
            
            epoch_loss += loss.item()
            
        epoch_loss /= step
        print(f"Training Loss: {epoch_loss:.4f}")

        # Validation (toutes les 2 epochs)
        if (epoch + 1) % 2 == 0:
            model.eval()
            with torch.no_grad():
                for val_data in val_loader:
                    val_inputs, val_labels = val_data["image"].to(device), val_data["label"].to(device)
                    val_outputs = model(val_inputs)
                    
                    # Formatage des sorties pour calculer le score Dice
                    val_outputs = torch.argmax(val_outputs, dim=1, keepdim=True)
                    val_outputs = torch.nn.functional.one_hot(val_outputs.squeeze(1), num_classes=3).permute(0, 3, 1, 2)
                    val_labels_onehot = torch.nn.functional.one_hot(val_labels.squeeze(1).long(), num_classes=3).permute(0, 3, 1, 2)
                    
                    dice_metric(y_pred=val_outputs, y=val_labels_onehot)

                metric = dice_metric.aggregate().item()
                dice_metric.reset()
                print(f"Validation Mean Dice: {metric:.4f}")

                if metric > best_metric:
                    best_metric = metric
                    best_metric_epoch = epoch + 1
                    torch.save(model.state_dict(), "best_segresnet_2d.pth")
                    print("--> Nouveau meilleur modèle sauvegardé !")

    print(f"Entraînement terminé. Meilleur Dice: {best_metric:.4f} à l'epoch {best_metric_epoch}")

if __name__ == "__main__":
    main()