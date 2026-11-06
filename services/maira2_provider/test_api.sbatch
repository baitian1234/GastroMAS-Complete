#!/usr/bin/env bash
#SBATCH --job-name=m1-gpu-guard
#SBATCH --partition=a100x4
#SBATCH --account=wangzheng
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --gres=gpu:1
#SBATCH --mem=48G
#SBATCH --time=01:30:00
#SBATCH --output=logs/m1-adapter-%j.out

set -euo pipefail
FIX=/scratch/lihao4/scratch_dataset/ict_finetuning/maira2_api_mcp/m1_api_deps
[[ -f "$FIX/READY" ]] || { echo "Run CPU dependency preflight first"; exit 1; }

PROJECT_ROOT="/scratch/lihao4/scratch_dataset/ict_finetuning/maira2_api_mcp"
cd "$PROJECT_ROOT"
# Check before unpacking environment, importing torch, or prefetching weights.
export M1_MIN_FREE_GIB="${M1_MIN_FREE_GIB:-24}"
export M1_GPU_REPORT="$PROJECT_ROOT/artifacts/gpu-check-${SLURM_JOB_ID}.json"
export M1_GPU_UUID_FILE="$PROJECT_ROOT/artifacts/gpu-check-${SLURM_JOB_ID}.uuid"
mkdir -p "$PROJECT_ROOT/artifacts"
/scratch/lihao4/software/miniconda3/envs/moviechat/bin/python -u "$PROJECT_ROOT/m1_nexent_adapter/gpu_guard.py"
# Pin the CUDA-verified GPU UUID; never select a different visible physical card.
export CUDA_VISIBLE_DEVICES="$(cat "$M1_GPU_UUID_FILE")"
export M1_DEVICE=cuda:0
ENV_STAGE=""
PREFETCH_PID=""
cleanup() {
    if [[ -n "$PREFETCH_PID" ]]; then
        kill "$PREFETCH_PID" 2>/dev/null || true
    fi
    if [[ -n "$ENV_STAGE" ]]; then
        rm -rf -- "$ENV_STAGE"
    fi
}
trap cleanup EXIT
if [[ -z "${MAIRA_PYTHON:-}" ]]; then
    ENV_ARCHIVE="${MAIRA_ENV_ARCHIVE:-/scratch/lihao4/scratch_dataset/ict_finetuning/maira2/inference-env.tar.gz}"
    ENV_STAGE="$(mktemp -d "/tmp/ict-maira2-${SLURM_JOB_ID}.XXXXXXXX")"
    tar -xzf "$ENV_ARCHIVE" -C "$ENV_STAGE"
    MAIRA_PYTHON="$ENV_STAGE/bin/python"
fi
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUNBUFFERED=1
export OMP_NUM_THREADS="${SLURM_CPUS_PER_TASK:-4}"
export PYTHONPATH="$FIX/site:$PROJECT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
export HF_HOME="$PROJECT_ROOT/artifacts/huggingface"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
mkdir -p artifacts
if [[ "${MAIRA_PREFETCH:-1}" == 1 ]]; then
    bash scripts/prefetch_weights.sh > "artifacts/prefetch-${SLURM_JOB_ID}.log" 2>&1 &
    PREFETCH_PID=$!
fi
export M1_IMAGE_BACKEND=maira
export M1_MODEL_DIR=/scratch/lihao4/scratch_dataset/ict_finetuning/maira2/model
export M1_IMAGE_DIR="$PROJECT_ROOT/data/openi/images"
# Historical pinned official weights: verify this still matches the intended model.
export M1_MODEL_VERSION=795a2b1cd4a310624b4e3d14b5a23e41fd273deb
export M1_STUDIES_FILE="$PROJECT_ROOT/m1_nexent_adapter/studies.example.json"
export M1_TEST_OUTPUT="$PROJECT_ROOT/artifacts/m1-api-${SLURM_JOB_ID}.json"
cd "$PROJECT_ROOT/m1_nexent_adapter"
"$MAIRA_PYTHON" run_api_test.py
if [[ -n "$PREFETCH_PID" ]]; then
    wait "$PREFETCH_PID"
    PREFETCH_PID=""
fi
