#!/bin/ksh 
#$ -q gpu
#$ -o result.out
#$ -j y
#$ -N atlas
cd $WORKDIR
cd /beegfs/data/work/imvia/in156281/atlas
source /beegfs/data/work/imvia/in156281/atlas/venv/bin/activate
module load python
export PYTHONPATH=/work/imvia/in156281/atlas/venv/lib/python3.9/site-packages:$PYTHONPATH
export MPLCONFIGDIR=/work/imvia/in156281/.cache/matplotlib
export TORCH_HOME=/work/imvia/in156281/atlas/.cache/torch
python train.py