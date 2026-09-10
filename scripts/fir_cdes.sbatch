#!/bin/bash
# Small CPU-only protocol/evaluator check. No GPU allocation is needed for sine.
#SBATCH --account=def-vganesh_cpu
#SBATCH --time=00:05:00
#SBATCH --cpus-per-task=1
#SBATCH --mem=2G
#SBATCH --output=slurm-%j.out
set -euo pipefail
module load python/3.11
export PYTHONPATH="$PWD/shinka-cdes:${PYTHONPATH:-}"
source .venv/bin/activate
python -m pytest shinka-cdes/tests/test_cdes.py -q
python shinka-cdes/examples/cdes_sine/demo.py --output "$PWD/results/fir-advisory"
python shinka-cdes/examples/cdes_sine/demo.py --enforce --output "$PWD/results/fir-enforced"
