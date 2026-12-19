#!/usr/bin/env python
"""Compare replacements' depth profiles with the real model's (BOS as a constant).

Each run dir holds a scores.jsonl with layer_influence_bos_zeroed (share of feature influence on the
logits by the feature's source layer). The baseline (the real MLPs as one node per layer and
position) gives the real profile r. For each variant with profile p, averaged over the prompts both
runs share: L1 = sum |p - r|, the share in layers 0-2 vs the real one, and a depth-checked
replacement = replacement (BOS as constant) x overlap, overlap = sum_l min(p_l, r_l) = 1 - L1/2:
per layer, feature influence beyond the real model's share counts as error.

  python depth_summary.py BASELINE_DIR NAME=DIR ... > table
"""
import json, os, sys
from pathlib import Path

# DEPTH_KEY=layer_total_bos_zeroed compares features + errors by layer instead of features only.
KEY = os.environ.get("DEPTH_KEY", "layer_influence_bos_zeroed")


def load(d):
    return {r["id"]: r for r in map(json.loads, (Path(d) / "scores.jsonl").read_text().splitlines()) if r.get(KEY)}


base = load(sys.argv[1])
out = {}
print("variant | replacement (BOS const) | depth-checked | L1 vs real | layers 0-2 share (real) | direct-to-logit layers 0-2")
for arg in sys.argv[2:]:
    name, d = arg.split("=", 1)
    rows = load(d)
    ids = [i for i in rows if i in base]
    n = len(ids)
    L = len(base[ids[0]][KEY])
    p = [sum(rows[i][KEY][l] for i in ids) / n for l in range(L)]
    r = [sum(base[i][KEY][l] for i in ids) / n for l in range(L)]
    rep = sum(rows[i].get("replacement_score_bos_zeroed", rows[i]["replacement_score"]) for i in ids) / n
    # Per prompt overlap, then averaged.
    ov = sum(sum(min(a, b) for a, b in zip(rows[i][KEY], base[i][KEY])) for i in ids) / n
    dc = sum(rows[i].get("replacement_score_bos_zeroed", rows[i]["replacement_score"]) *
             sum(min(a, b) for a, b in zip(rows[i][KEY], base[i][KEY])) for i in ids) / n
    l1 = sum(abs(a - b) for a, b in zip(p, r))
    direct = sum(sum(rows[i]["layer_direct_bos_zeroed"][:3]) for i in ids) / n if rows[ids[0]].get("layer_direct_bos_zeroed") else float("nan")
    out[name] = {"n": n, "profile": p, "real_profile": r, "replacement_bos_zeroed": rep, "depth_checked": dc,
                 "overlap": ov, "l1": l1, "early_share": sum(p[:3]), "real_early_share": sum(r[:3]), "direct_early_share": direct}
    print(f"{name} | {rep:.3f} | {dc:.3f} | {l1:.3f} | {sum(p[:3]):.3f} ({sum(r[:3]):.3f}) | {direct:.3f}")
Path(f"depth_summary_{KEY}.json").write_text(json.dumps(out, indent=2))
