#!/usr/bin/env python
"""Fit the neuron baseline's linear correction, per layer, by least squares.

out = y W_recon + x W_skip + b, where y is the TopK neuron reconstruction and x the MLP's input
(ln2.hook_normalized), fit to the true MLP output on Pile training text, without the paper's KL term
on the model's output (arXiv 2610.24521, App. A.1). --mode picks which terms are fit:
  recon_skip: W_recon, W_skip and b (the paper's "recon+skip").
  recon:      W_recon and b, no skip (the paper's "recon"). Attribution gets no input->output path.
  skip:       W_skip and b on top of the raw reconstruction (W_recon = identity).
  linear:     W_skip and b alone (W_recon = 0): a linear map from the MLP's input to its output, with no
              neurons, as a floor for the sparse replacements.
One pass over the data fits every mode given; each goes to OUT/MODE unless only one is given.
--attn fits on the inputs and MLP outputs of a model whose attention is replaced (e.g. by Lorsa), so the
correction matches the model it will run in.

  .venv/bin/python eval/fit_neuron_correction.py --out runs/neuron-correction-k64
  .venv/bin/python eval/fit_neuron_correction.py --out runs/neuron-fits-k64 --mode recon --mode skip
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from safetensors.torch import save_file

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--top-k", type=int, default=64)
    ap.add_argument("--tokens", type=int, default=262_144)
    ap.add_argument("--ridge", type=float, default=1e-3, help="Relative ridge penalty on the normal equations")
    ap.add_argument("--mode", action="append", choices=["recon_skip", "recon", "skip", "linear"],
                    help="Terms to fit (repeatable, default recon_skip)")
    ap.add_argument("--attn", help="Attention replacement to run during the fit, as run_eval.py specs it")
    args = ap.parse_args()

    import torch

    from llamascopium import LanguageModelConfig, load_model
    from neurons import NeuronReplacement
    from train import packed_windows

    model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.bfloat16,
                                           backend="transformer_lens"))
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    d = model.cfg.d_model
    n_layers = model.cfg.n_layers
    hooks = [f"blocks.{l}.{h}" for l in range(n_layers) for h in ("ln2.hook_normalized", "hook_mlp_out")]
    mods = [NeuronReplacement(model, l, top_k=args.top_k) for l in range(n_layers)]
    attn_hooks = []
    if args.attn:
        from run_eval import load_replacement

        attn = sorted(load_replacement(args.attn, model, args.top_k, "half", "cuda", torch.bfloat16),
                      key=lambda m: int(m.cfg.hook_point_out.split(".")[1]))
        assert [m.cfg.hook_point_out for m in attn] == [f"blocks.{l}.hook_attn_out" for l in range(n_layers)]
        stash: dict[int, torch.Tensor] = {}
        for l, m in enumerate(attn):
            attn_hooks.append((f"blocks.{l}.ln1.hook_normalized", lambda x, hook, l=l: stash.__setitem__(l, x)))
            attn_hooks.append((f"blocks.{l}.hook_attn_out",
                               lambda y, hook, l=l, m=m: m.decode(m.encode(stash[l].to(torch.bfloat16))).to(y.dtype)))
    # Normal equations of [y, x, 1] -> target, per layer, in float64.
    ata = torch.zeros(n_layers, 2 * d + 1, 2 * d + 1, dtype=torch.float64, device="cuda")
    atb = torch.zeros(n_layers, 2 * d + 1, d, dtype=torch.float64, device="cuda")
    cfg = {"dataset": {"path": "monology/pile-uncopyrighted", "split": "train", "text_column": "text",
                       # The last training file: the transcoders train from the first ones.
                       "data_files": {"train": "train/29.jsonl.zst"}},
           "context_size": 1024, "model_batch_size": 1 if args.attn else 4, "num_workers": 2}
    seen = 0
    with torch.no_grad():
        for tokens in packed_windows(cfg, model.tokenizer):
            with model.hooks(fwd_hooks=attn_hooks):
                _, cache = model.run_with_cache(tokens.cuda(), names_filter=hooks)
            keep = tokens.cuda().ne(model.tokenizer.bos_token_id)
            for l, m in enumerate(mods):
                x = cache[f"blocks.{l}.ln2.hook_normalized"][keep].float()
                t = cache[f"blocks.{l}.hook_mlp_out"][keep].float()
                y = m.decode(m.encode(x)).float()
                a = torch.cat([y, x, torch.ones_like(x[:, :1])], -1).double()
                ata[l] += a.T @ a
                atb[l] += a.T @ t.double()
            seen += int(keep.sum())
            del cache
            print(f"[fit] {seen:,}/{args.tokens:,} tokens", flush=True)
            if seen >= args.tokens:
                break
    modes = args.mode or ["recon_skip"]
    eye = torch.eye(d, dtype=torch.float64, device="cuda")
    # Columns of the design matrix: y = [0, d), x = [d, 2d), 1 = 2d.
    cols = {"recon_skip": list(range(2 * d + 1)), "recon": list(range(d)) + [2 * d], "skip": list(range(d, 2 * d + 1)),
            "linear": list(range(d, 2 * d + 1))}
    for mode in modes:
        out = args.out if len(modes) == 1 else args.out / mode
        out.mkdir(parents=True, exist_ok=True)
        idx = torch.tensor(cols[mode], device="cuda")
        for l in range(n_layers):
            a = ata[l][idx][:, idx]
            b = atb[l][idx]
            if mode == "skip":  # fit the residual t - y, so the reconstruction passes through unchanged
                b = b - ata[l][idx][:, :d]
            reg = args.ridge * a.diagonal().mean() * torch.eye(len(cols[mode]), dtype=torch.float64, device="cuda")
            w = torch.linalg.solve(a + reg, b)
            z = torch.zeros(d, d, dtype=torch.float64, device="cuda")
            W_recon = eye if mode == "skip" else z if mode == "linear" else w[:d]
            W_skip = w[d : 2 * d] if mode == "recon_skip" else (w[:d] if mode in ("skip", "linear") else z)
            save_file({"W_recon": W_recon.float().cpu().contiguous(), "W_skip": W_skip.float().cpu().contiguous(),
                       "b": w[-1].float().cpu().contiguous()}, str(out / f"layer_{l:02d}.safetensors"),
                      metadata={"mode": mode, "top_k": str(args.top_k), "tokens": str(seen)})
        print(f"[fit] {mode}: saved {n_layers} corrections to {out}")


if __name__ == "__main__":
    main()
