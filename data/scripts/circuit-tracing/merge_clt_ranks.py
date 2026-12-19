"""Merge the per-process parts of a CLT written by train_clt.py (final/, snap-<N>M/ or resume/) into one
llamascopium folder, unfolded (as in training): convert it with eval/clt_to_circuit_tracer.py --unfolded.
merge_clt_ranks.py RANKS_DIR CONFIG_JSON OUT_DIR"""
import json, shutil, sys
from pathlib import Path
import torch
from safetensors.torch import save_file
src, cfg_path, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
ranks = sorted(src.glob("rank*.pt"), key=lambda p: int(p.stem[4:]))
states = [torch.load(p, mmap=True, map_location="cpu", weights_only=False) for p in ranks]
cfg = json.loads(cfg_path.read_text())
d_sae = round(cfg["d_model"] * cfg["expansion_factor"])
print("ranks", len(ranks), "tokens", states[0]["tokens"], "d_sae", d_sae, flush=True)
sd = {}
for k, v0 in states[0]["sae"].items():
    parts = [s["sae"][k] for s in states]
    dims = [d for d in range(v0.dim()) if v0.shape[d] * len(parts) == d_sae]
    if dims:
        sd[k] = torch.cat(parts, dims[-1]).float().contiguous()
    else:
        assert all(torch.equal(p, v0) for p in parts), k
        sd[k] = v0.float().contiguous()
for h, v in states[0]["norms"].items():
    sd[f"dataset_average_activation_norm.{h}"] = torch.tensor(float(v))
out.mkdir(parents=True, exist_ok=True)
save_file(sd, str(out / "sae_weights.safetensors"))
shutil.copy(cfg_path, out / "config.json")
(out / "rebuilt.json").write_text(json.dumps({"from": str(src), "tokens": states[0]["tokens"], "unfolded": True}))
print("saved", out, {k: tuple(v.shape) for k, v in list(sd.items())[:3]}, flush=True)
