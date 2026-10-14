import nibabel as nib
import numpy as np

# Define the path to your mask file
file_path = 'lb0.nii.gz'

# 1. Load the compressed NIfTI file
mask_img = nib.load(file_path)

# 2. Extract the actual pixel/voxel data as a NumPy array
mask_data = mask_img.get_fdata()

# Print basic information about the mask
print(f"Image dimensions: {mask_data.shape}")
print(f"Unique values in the mask (e.g., background vs ROI): {np.unique(mask_data)}")

# 3. (Optional) Save it as an uncompressed .nii file
# nib.save(mask_img, 'uncompressed_mask.nii')