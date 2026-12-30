#!/bin/ksh 
#$ -q gpu
#$ -o result.out
#$ -j y
#$ -N atlas
cd $WORKDIR
cd /beegfs/data/work/c-2iia/lt407392/atlas-segmentation
source /beegfs/data/work/c-2iia/lt407392/atlas-segmentation/venv/bin/activate
module load python
export PYTHONPATH=/work/c-2iia/lt407392/atlas-segmentation/venv/lib/python3.9/site-packages:$PYTHONPATH
export MPLCONFIGDIR=/work/c-2iia/lt407392/.cache/matplotlib
export TORCH_HOME=/work/c-2iia/lt407392/atlas-segmentation/.cache/torch
python train.py