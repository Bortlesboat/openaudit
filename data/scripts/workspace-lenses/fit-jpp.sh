#!/usr/bin/env bash
# Fit and score one J++ Lens with the jpp_lens recipe, on a GPU pod.
#
# Usage (on the pod, from this folder, after ./fit-rlens.sh setup <hf-model>):
#   ./fit-jpp.sh <hf-model> <slug> <n-prompts> [<J-Lens path in neuronpedia/jacobian-lens>]
#   ./fit-jpp.sh google/gemma-2-9b gemma-2-9b 96 \
#     gemma-2-9b/jlens/Salesforce-wikitext/gemma-2-9b_jacobian_lens.pt
#
# The stages are the recipe's: grade, router, expert shard, merge, expert weights, eval. The
# router uses the recipe's defaults (1000 WikiText-103 prompts) and the experts the first
# <n-prompts>. Our 2026-12 fits used 96 prompts, or 64 for models of 12B and up. The layers are
# every block but the final one, which is the target. With the 4th argument, the eval also
# scores that J-Lens. Each stage is skipped when its output exists, so a stopped run continues.
#
# Environment:
#   JPP_DIR            jpp_lens checkout, set up by fit-rlens.sh setup (default: /root/jpp_lens)
#   JPP_OUT_DIR        output root; the run writes <JPP_OUT_DIR>/<slug> (default: /workspace/jpp)
#   JPP_ROUTER_ON_GPU  1 = the router's PCA and k-means on the GPU, one layer at a time
#   ROUTER_CHUNKS      n > 1 = fit the router n layer chunks at a time (router_chunks.sh)
#   JPP_ROWS_PER_PASS  Jacobian rows per backward pass (default: the recipe's). 64 is faster on
#                      an H200 for models up to about 9B.
#   NP_GRADE           Neuronpedia's grade.py, as in fit-rlens.sh
set -euo pipefail
[ $# -ge 3 ] || { sed -n 2,7p "$0"; exit 1; }
HF=$1; SLUG=$2; NP=$3; JLENS=${4:-}
HERE=$(cd "$(dirname "$0")" && pwd)
JPP_DIR=${JPP_DIR:-/root/jpp_lens}
NP_GRADE=${NP_GRADE:-/root/np/utils/neuronpedia-utils/neuronpedia_utils/jlens/jpp/grade.py}
OUT=${JPP_OUT_DIR:-/workspace/jpp}/$SLUG
export HF_HOME=${HF_HOME:-/workspace/hf}
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-8}
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$OUT"
cd "$JPP_DIR"
py() { uv run --extra cu128 python "$@"; }
cli() { py "$HERE/jpp_cli_gpu.py" "$@"; }
rows=()
if [ -n "${JPP_ROWS_PER_PASS:-}" ]; then rows=(--jacobian-rows-per-pass "$JPP_ROWS_PER_PASS"); fi
stamp() { echo "=== $(date -u +%H:%M:%S) $SLUG $*"; }

LAYERS=$(py -c "
import sys
from transformers import AutoConfig
c = AutoConfig.from_pretrained(sys.argv[1])
c = getattr(c, 'text_config', None) or c
print(','.join(str(i) for i in range(c.num_hidden_layers - 1)))" "$HF")

stamp grade
[ -f "$OUT/correctness.csv" ] || py "$NP_GRADE" --hf-model-name "$HF" --layers "$LAYERS" --out "$OUT/correctness.csv"

stamp fit-router
if [ ! -f "$OUT/router.pt" ]; then
  if [ "${ROUTER_CHUNKS:-1}" -gt 1 ]; then
    "$HERE/router_chunks.sh" "$HF" "$LAYERS" "$ROUTER_CHUNKS" "$OUT/router.pt"
  else
    cli fit-router --hf-model-name "$HF" --layers "$LAYERS" --out "$OUT/router.pt"
  fi
fi

stamp fit-shard n="$NP"
if [ ! -f "$OUT/shard_dir.txt" ]; then
  cli fit-shard --hf-model-name "$HF" --layers "$LAYERS" --router-path "$OUT/router.pt" \
    --num-prompts "$NP" "${rows[@]}" --artifacts-base-dir "$OUT/artifacts" \
    --checkpoint-name "${SLUG}_experts" | tail -1 >"$OUT/shard_dir.txt"
fi

stamp merge-experts
[ -f "$OUT/experts.pt" ] || cli merge-experts --checkpoint-dirs "$(cat "$OUT/shard_dir.txt")" \
  --checkpoint-name "${SLUG}_experts" --out "$OUT/experts.pt" --pooled-lens-out "$OUT/pooled_lens.pt"

stamp fit-weights
[ -f "$OUT/jpp_lens.pt" ] || cli fit-weights --hf-model-name "$HF" --layers "$LAYERS" \
  --experts "$OUT/experts.pt" --correctness-csv "$OUT/correctness.csv" \
  --cache-path "$OUT/readout_cache.pt" --out "$OUT/jpp_lens.pt"

stamp evaluate
lenses=("$OUT/jpp_lens.pt" "$OUT/pooled_lens.pt")
if [ -n "$JLENS" ]; then
  lenses+=("$(py -c "import sys; from huggingface_hub import hf_hub_download as d
print(d('neuronpedia/jacobian-lens', sys.argv[1]))" "$JLENS")")
fi
cli evaluate --hf-model-name "$HF" --layers "$LAYERS" --correctness-csv "$OUT/correctness.csv" \
  --lens "${lenses[@]}" logit --out "$OUT/eval_ranks.csv"
cat "$OUT/eval_ranks_pass_at_k.csv"
stamp done
