#!/usr/bin/env python
"""How a cross-layer transcoder's decoder norm splits by target-layer offset (own layer, +1, +2, ...).

For each feature read at layer l, ||W_dec[l -> t]|| for t = l..L-1. Reports the share of total
decoder norm (summed over features) at each offset, overall and for early (0-8), middle (9-17) and
late (18-25) source layers, and the share of features whose own-layer decoder is under half their
total norm. Input: a folder of W_dec_{l}.safetensors (circuit-tracer's CLT format).

  python clt_decoder_offsets.py DIR OUT.json
"""
import glob, json, sys
from pathlib import Path

import torch
from safetensors import safe_open

d, out = Path(sys.argv[1]), Path(sys.argv[2])
files = {int(Path(p).stem.split("_")[-1]): p for p in glob.glob(str(d / "W_dec_*.safetensors"))}
L = len(files)
by_offset = torch.zeros(L, dtype=torch.float64)
by_group = {g: torch.zeros(L, dtype=torch.float64) for g in ("early", "middle", "late")}
own_minor, n_feat = 0, 0
per_layer_own = []
for l in sorted(files):
    with safe_open(files[l], "pt") as h:
        w = h.get_tensor(f"W_dec_{l}")  # (d_sae, L - l, d_model)
    norms = torch.cat([c.float().norm(dim=-1) for c in w.split(2048)]).double()  # (d_sae, L - l)
    del w
    tot = norms.sum(0)
    by_offset[: L - l] += tot
    g = "early" if l <= 8 else "middle" if l <= 17 else "late"
    by_group[g][: L - l] += tot
    alive = norms.sum(1) > 0
    own_minor += int(((norms[:, 0] < 0.5 * norms.sum(1)) & alive).sum())
    n_feat += int(alive.sum())
    per_layer_own.append(float(tot[0] / tot.sum()))
res = {
    "share_by_offset": (by_offset / by_offset.sum()).tolist(),
    "share_by_offset_by_source_group": {g: (v / v.sum()).tolist() for g, v in by_group.items()},
    "own_layer_share_by_source_layer": per_layer_own,
    "features_own_layer_under_half": own_minor / n_feat,
    "n_features": n_feat,
}
out.write_text(json.dumps(res, indent=2))
s = res["share_by_offset"]
print("own %.3f +1 %.3f +2 %.3f +3..5 %.3f +6.. %.3f; features with own-layer < half: %.3f" % (
    s[0], s[1], s[2], sum(s[3:6]), sum(s[6:]), res["features_own_layer_under_half"]))
