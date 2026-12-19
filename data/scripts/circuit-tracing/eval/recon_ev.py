#!/usr/bin/env python
"""Reconstruction quality of MLP replacements on held-out Pile text (the val file, not trained on).

For each layer: explained variance of hook_mlp_out, 1 - sum((y - y_hat)^2) / sum((y - mean(y))^2),
over all non-BOS tokens, the same for every replacement.

  .venv/bin/python eval/recon_ev.py --replacement neurons --replacement transcoders:runs/pilot
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def val_batches(tokenizer, n_ctx: int, ctx: int, data: str = "pile"):
    """n_ctx windows of ctx tokens, documents packed with BOS between them: from the Pile val file, or
    (data="fineweb") from FineWeb-Edu's first 10BT-sample file, text none of the replacements train on."""
    import torch
    from datasets import load_dataset

    if data == "fineweb":
        ds = load_dataset("HuggingFaceFW/fineweb-edu", data_files={"val": "sample/10BT/000_00000.parquet"},
                          split="val", streaming=True)
    else:
        ds = load_dataset("monology/pile-uncopyrighted", data_files={"val": "val.jsonl.zst"}, split="val",
                          streaming=True)
    buf: list[int] = []
    out = []
    for doc in ds:
        buf += [tokenizer.bos_token_id] + tokenizer(doc["text"], add_special_tokens=False)["input_ids"]
        while len(buf) >= ctx - 1 and len(out) < n_ctx:
            out.append([tokenizer.bos_token_id] + buf[: ctx - 1])
            buf = buf[ctx - 1 :]
        if len(out) >= n_ctx:
            return torch.tensor(out)
    return torch.tensor(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--replacement", action="append", required=True)
    ap.add_argument("--top-k", type=int, default=64)
    ap.add_argument("--n-ctx", type=int, default=64)
    ap.add_argument("--ctx", type=int, default=1024)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    import torch

    from llamascopium import LanguageModelConfig, load_model
    from run_eval import load_replacement

    model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.bfloat16,
                                           backend="transformer_lens"))
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    tokens = val_batches(model.tokenizer, args.n_ctx, args.ctx)
    n_layers = model.cfg.n_layers
    hooks = [f"blocks.{l}.{h}" for l in range(n_layers) for h in ("ln2.hook_normalized", "hook_mlp_out")]
    reps = {spec: load_replacement(spec, model, args.top_k, "half", "cuda", torch.float32) for spec in args.replacement}

    # Running sums per replacement and layer: squared error, and sum / sum of squares of y.
    err = {s: torch.zeros(n_layers, dtype=torch.float64) for s in reps}
    y_sum = torch.zeros(n_layers, model.cfg.d_model, dtype=torch.float64)
    y_sq = torch.zeros(n_layers, dtype=torch.float64)
    n = 0
    with torch.no_grad():
        for i in range(0, len(tokens), args.batch):
            _, cache = model.run_with_cache(tokens[i : i + args.batch].cuda(), names_filter=hooks)
            for l in range(n_layers):
                x = cache[f"blocks.{l}.ln2.hook_normalized"][:, 1:].float().reshape(-1, model.cfg.d_model)
                y = cache[f"blocks.{l}.hook_mlp_out"][:, 1:].float().reshape(-1, model.cfg.d_model)
                if l == 0:
                    n += y.shape[0]
                y_sum[l] += y.sum(0).double().cpu()
                y_sq[l] += y.pow(2).sum().double().cpu()
                for s, mods in reps.items():
                    m = mods[l]
                    y_hat = m.decode(m.encode(x)).float()
                    err[s][l] += (y - y_hat).pow(2).sum().double().cpu()
            del cache
    total_var = y_sq - y_sum.pow(2).sum(-1) / n
    result = {"tokens": n, "ev": {s: (1 - err[s] / total_var).tolist() for s in reps}}
    for s, ev in result["ev"].items():
        print(f"{s}: mean {sum(ev) / len(ev):.3f}  " + " ".join(f"{v:.2f}" for v in ev))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
