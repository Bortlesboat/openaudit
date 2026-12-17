#!/usr/bin/env bash
# Fit a J++ Lens for each row of a queue file, one after another, with fit-jpp.sh.
#
# Usage (on the pod, from this folder, after ./fit-rlens.sh setup <any model>):
#   ./run_queue.sh <queue.tsv>
#
# Each row is: np_id, hf_id, n_prompts, J-Lens path (tab-separated; see queue.example.tsv).
# Each fit is converted with Neuronpedia's convert-jpp-lens.py to
# <QUEUE_DIR>/exports/<np_id>/jpp/Salesforce-wikitext/, and logged to <QUEUE_DIR>/logs/<np_id>.log.
# A row whose export exists is skipped. A failed row is marked in status.tsv and the queue goes on.
# The queue stops before the next row when <QUEUE_DIR>/STOP exists. After each row, the model's
# weights and the shard checkpoints are deleted, to keep the disk free.
set -uo pipefail
QUEUE=${1:?queue.tsv}
HERE=$(cd "$(dirname "$0")" && pwd)
Q=${QUEUE_DIR:-/workspace/queue}
export JPP_DIR=${JPP_DIR:-/root/jpp_lens} JPP_OUT_DIR=${JPP_OUT_DIR:-/workspace/jpp}
export HF_HOME=${HF_HOME:-/workspace/hf} OMP_NUM_THREADS=${OMP_NUM_THREADS:-8}
NP_CONVERT=${NP_CONVERT:-/root/np/utils/neuronpedia-utils/neuronpedia_utils/jlens/jpp/convert-jpp-lens.py}
mkdir -p "$Q/logs" "$Q/exports"
commit=$(git -C "$JPP_DIR" rev-parse --short HEAD)
while IFS=$'\t' read -r np hf n jl; do
  [ -z "$np" ] && continue
  [ -f "$Q/STOP" ] && { echo "STOP file; stopping before $np"; break; }
  export_dir="$Q/exports/$np/jpp/Salesforce-wikitext"
  if ls "$export_dir"/*_jpp_lens.pt >/dev/null 2>&1; then continue; fi
  start=$(date +%s)
  printf '%s\tstart\t%s\n' "$np" "$(date -u +%FT%TZ)" >>"$Q/status.tsv"
  if "$HERE/fit-jpp.sh" "$hf" "$np" "$n" "$jl" >"$Q/logs/$np.log" 2>&1 &&
    (cd "$JPP_DIR" && uv run --extra cu128 python "$NP_CONVERT" "$JPP_OUT_DIR/$np/jpp_lens.pt" \
      --np-model-id "$np" --hf-model-name "$hf" --out-dir "$Q/exports" \
      --source "OpenAudit J++ fit (jpp_lens@$commit recipe, $n prompts)" >>"$Q/logs/$np.log" 2>&1); then
    cp "$JPP_OUT_DIR/$np/eval_ranks_pass_at_k.csv" "$export_dir/" 2>/dev/null
    printf '%s\tok\t%smin\n' "$np" $((($(date +%s) - start) / 60)) >>"$Q/status.tsv"
  else
    printf '%s\tFAILED\t%smin\n' "$np" $((($(date +%s) - start) / 60)) >>"$Q/status.tsv"
  fi
  rm -rf "$HF_HOME/hub/models--${hf//\//--}" "$JPP_OUT_DIR/$np/artifacts"
done <"$QUEUE"
printf 'queue\tdone\t%s\n' "$(date -u +%FT%TZ)" >>"$Q/status.tsv"
