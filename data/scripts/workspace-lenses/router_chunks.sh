#!/usr/bin/env bash
# Fit the jpp_lens router in layer chunks, then merge the chunks into one router file.
#
# Usage (from a jpp_lens checkout, as fit-router):
#   router_chunks.sh <hf-model> <layers> <n-chunks> <out.pt> [more fit-router flags...]
#   router_chunks.sh google/gemma-2-27b 0,1,...,44 4 router.pt --num-prompts 1000
# PY is the Python to run (default: uv run --extra cu128 python).
#
# The router pools every routed layer's activations in host RAM before it fits. With all layers
# routed, a large model can run out of RAM. Each layer's PCA and k-means is fitted on its own,
# with the same seed and prompts, so fitting the layers in chunks and joining the per-layer
# routers gives the same router as one run, with about 1/<n-chunks> of the pooled activations.
# The cost is one forward pass over the prompts per chunk. A chunk whose file exists is skipped.
set -euo pipefail
[ $# -ge 4 ] || { sed -n 2,13p "$0"; exit 1; }
HF=$1; LAYERS=$2; N=$3; OUT=$4; shift 4
HERE=$(cd "$(dirname "$0")" && pwd)
read -r -a PY <<<"${PY:-uv run --extra cu128 python}"

IFS=, read -r -a all <<<"$LAYERS"
per=$(( (${#all[@]} + N - 1) / N ))
parts=()
for (( i = 0; i < N; i++ )); do
  chunk=("${all[@]:i*per:per}")
  [ ${#chunk[@]} -gt 0 ] || break
  part="$OUT.chunk$i"
  parts+=("$part")
  [ -f "$part" ] && continue
  echo "=== router chunk $((i + 1))/$N: layers ${chunk[0]}-${chunk[${#chunk[@]}-1]}"
  "${PY[@]}" "$HERE/jpp_cli_gpu.py" fit-router --hf-model-name "$HF" \
    --layers "$(IFS=,; echo "${chunk[*]}")" --out "$part.tmp" "$@"
  mv "$part.tmp" "$part"
done

"${PY[@]}" - "$OUT" "${parts[@]}" <<'PYEOF'
import json
import sys
from pathlib import Path

from workspace_lens.routing.router import ActivationRouterCollection

out, *parts = sys.argv[1:]
routers = [ActivationRouterCollection.load(p) for p in parts]
first = routers[0]
for p, r in zip(parts, routers):
    same = (r.num_clusters, r.projection_dim, r.seed, r.kmeans_max_iterations) == (
        first.num_clusters, first.projection_dim, first.seed, first.kmeans_max_iterations)
    if not same:
        sys.exit(f"{p} was fitted with other router settings than {parts[0]}")
merged = ActivationRouterCollection(
    first.num_clusters, first.projection_dim, seed=first.seed,
    kmeans_max_iterations=first.kmeans_max_iterations)
for p, r in zip(parts, routers):
    overlap = merged.layer_routers_L_dict.keys() & r.layer_routers_L_dict.keys()
    if overlap:
        sys.exit(f"{p} repeats layers {sorted(overlap)}")
    merged.layer_routers_L_dict.update(r.layer_routers_L_dict)
merged.layer_routers_L_dict = dict(sorted(merged.layer_routers_L_dict.items()))
merged.save(out)
# One stamp for the joined router, as fit-router writes: the first chunk's, with every layer.
stamp = json.loads(Path(f"{parts[0]}_stamp.json").read_text())
stamp["args"].update(layers=sorted(merged.layer_routers_L_dict), out=out)
stamp["router_chunks"] = len(parts)
Path(out).with_name(Path(out).stem + "_stamp.json").write_text(json.dumps(stamp, indent=2))
print(f"router: {len(merged.layer_routers_L_dict)} layers from {len(parts)} chunks -> {out}")
PYEOF
for part in "${parts[@]}"; do rm -f "$part" "${part}_stamp.json"; done
