#!/usr/bin/env python
"""Convert our per-layer transcoders (llamascopium format) to circuit-tracer's single-layer format,
so that the same transcoders can be scored with circuit-tracer's attribution as a cross-check.

llamascopium gates TopK on hidden_pre * ||W_D|| and then divides by it again; folding the decoder
norm into the encoder (and its inverse into the decoder) gives the same features up to scale and
the same reconstruction, with a plain ReLU + TopK on the pre-activations.

  .venv/bin/python eval/to_circuit_tracer.py /path/to/plt/gpu0 /path/to/plt/gpu1 runs/ct-format/plt
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch
from safetensors.torch import save_file


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", type=Path, nargs="+", help="run folders with layer_XX subfolders, then the output folder")
    args = ap.parse_args()
    from llamascopium.models.sparse_dictionary import SparseDictionary

    args.out = args.runs.pop()
    args.out.mkdir(parents=True, exist_ok=True)
    layers = sorted((d for r in args.runs for d in r.glob("layer_*")), key=lambda d: int(d.name.split("_")[1]))
    assert [int(d.name.split("_")[1]) for d in layers] == list(range(len(layers))), layers
    worst = 0.0
    for i, d in enumerate(layers):
        m = SparseDictionary.from_pretrained(str(d), device="cuda", dtype=torch.float32)
        assert m.cfg.act_fn == "topk" and not m.cfg.use_glu_encoder
        with torch.no_grad():
            dn = m.decoder_norm() if m.cfg.sparsity_include_decoder_norm else torch.ones_like(m.b_E)
            sd = {"W_enc": (m.W_E * dn).T.contiguous(), "b_enc": m.b_E * dn,
                  "W_dec": (m.W_D / dn[:, None]).contiguous(), "b_dec": m.b_D}
            x = torch.randn(256, m.cfg.d_model, device="cuda") * 1.0
            ref = m.decode(m.encode(x))
            pre = x @ sd["W_enc"].T + sd["b_enc"]
            pre = pre * pre.gt(0)
            _, idx = pre.topk(m.cfg.top_k, dim=-1)
            acts = torch.zeros_like(pre).scatter_(-1, idx, pre.gather(-1, idx))
            rec = acts @ sd["W_dec"] + sd["b_dec"]
            err = float((rec - ref).norm() / ref.norm())
        worst = max(worst, err)
        save_file({k: v.detach().cpu() for k, v in sd.items()}, str(args.out / f"layer_{i}.safetensors"))
        print(f"[convert] {d.name}: k={m.cfg.top_k} max rel diff vs llamascopium {err:.2e}", flush=True)
    (args.out / "meta.json").write_text(json.dumps({
        "source": [str(r) for r in args.runs], "n_layers": len(layers), "top_k": m.cfg.top_k,
        "feature_input_hook": m.cfg.hook_point_in.split(".", 2)[2],
        "feature_output_hook": m.cfg.hook_point_out.split(".", 2)[2], "worst_rel_diff": worst}, indent=2))
    print(f"[convert] {len(layers)} layers, worst rel diff {worst:.2e}")


if __name__ == "__main__":
    main()
